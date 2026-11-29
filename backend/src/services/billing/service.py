"""The subscription lifecycle (S4.1.2).

One rule holds it together: **a user's tier is derived from their live subscription and nothing else**.
Every state change ends in `_sync_tier`, which mirrors the result onto `users.tier` (read on every
request), so there is no way for the two to disagree for longer than a transaction.

Webhooks are the source of truth for money: they are verified before anything is read from them,
applied exactly once (a redelivery is a no-op), and only ever move a subscription we already know.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta, timezone
from uuid import UUID

from src.config import Settings
from src.models.billing import (
    BillingEvent,
    BillingStatus,
    InvoicePublic,
    InvoiceRecord,
    PlanPublic,
    SubscriptionPublic,
    SubscriptionRecord,
    SubscriptionStatus,
)
from src.repositories.subscription_repository import SubscriptionRepository
from src.services.billing.base import BillingProvider, BillingUnavailableError
from src.services.billing.entitlements import FALLBACK_TIER, Entitlements
from src.services.billing.receipts import build_receipt
from src.services.email.mailer import EmailError, Mailer

logger = logging.getLogger(__name__)

LIVE = (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE)


class PlanNotFoundError(Exception):
    """Raised when asked to subscribe to a plan that does not exist."""


class AlreadySubscribedError(Exception):
    """Raised when a user with a live subscription tries to start another (cancel the first, then switch)."""


class NoSubscriptionError(Exception):
    """Raised when asked to cancel or resume and the user has no live subscription (or nothing to undo)."""


class UnknownSubscriptionError(Exception):
    """Raised when a verified webhook names a subscription we have no record of (it may simply have arrived
    early, so the endpoint answers with an error and the processor redelivers)."""


class BillingService:
    """Creates subscriptions and applies what the payment processor tells us."""

    def __init__(
        self,
        subscriptions: SubscriptionRepository,
        provider: BillingProvider,
        settings: Settings,
        commit: Callable[[], Awaitable[None]],
        mailer: Mailer,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            subscriptions: Subscription persistence (also mirrors the tier onto the user).
            provider: The payment processor seam.
            settings: Plans, grace period and entitlements.
            commit: Commits the current transaction.
            mailer: Sends the receipt for every charge.
            now: Injectable clock, for tests.
        """
        self._subs = subscriptions
        self._provider = provider
        self._settings = settings
        self._commit = commit
        self._mailer = mailer
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._entitlements = Entitlements(settings)

    # --- reading -----------------------------------------------------------------------------------

    def plans(self) -> list[PlanPublic]:
        """The plans on offer, cheapest first, with what each unlocks."""
        return [
            PlanPublic(
                id=plan_id, name=plan.name, price_cents=plan.price_cents, currency=plan.currency,
                period_days=plan.period_days, features=self._entitlements.features_of(plan_id),
            )
            for plan_id, plan in sorted(self._settings.plans.items(), key=lambda kv: kv[1].price_cents)
        ]

    async def status(self, user_id: UUID) -> BillingStatus:
        """What the billing screen shows. Lapsed subscriptions are expired first, so it is never stale."""
        await self.expire_lapsed(user_id)
        sub = await self._subs.current_for_user(user_id)
        return BillingStatus(
            available=self._provider.available,
            descriptor=self._settings.billing_descriptor,
            tier=sub.plan if sub and sub.status in LIVE else FALLBACK_TIER,
            subscription=self._public(sub) if sub and sub.status in LIVE else None,
            plans=self.plans(),
        )

    @staticmethod
    def _public(sub: SubscriptionRecord) -> SubscriptionPublic:
        return SubscriptionPublic(
            plan=sub.plan, status=sub.status, renews_at=sub.current_period_end, cancel_at_period_end=sub.cancel_at_period_end
        )

    async def _tier_of(self, user_id: UUID) -> str:
        sub = await self._subs.current_for_user(user_id)
        return sub.plan if sub and sub.status in LIVE else FALLBACK_TIER

    # --- subscribing -------------------------------------------------------------------------------

    async def subscribe(self, user_id: UUID, plan_id: str) -> tuple[SubscriptionStatus, str | None]:
        """Start a subscription.

        Returns:
            The resulting status (`active` if the provider took payment at once, else `pending`) and the
            hosted payment page to send the user to, if any.

        Raises:
            PlanNotFoundError: No such plan.
            BillingUnavailableError: No payment provider is configured.
            AlreadySubscribedError: The user already has a live subscription.
        """
        plan = self._settings.plans.get(plan_id)
        if plan is None:
            raise PlanNotFoundError(plan_id)
        if not self._provider.available:
            raise BillingUnavailableError("billing is not set up")
        await self.expire_lapsed(user_id)
        existing = await self._subs.current_for_user(user_id)
        if existing is not None and existing.status in LIVE:
            raise AlreadySubscribedError(existing.plan)
        if existing is not None:  # an abandoned checkout: replace it rather than leave a ghost behind
            await self._subs.update(existing.id, status=SubscriptionStatus.EXPIRED)

        start = await self._provider.create_checkout(user_id, plan_id, plan)
        period_end = self._now() + timedelta(days=plan.period_days) if start.paid else None
        sub = await self._subs.add(
            user_id=user_id, plan=plan_id, status=SubscriptionStatus.ACTIVE if start.paid else SubscriptionStatus.PENDING,
            provider=self._provider.name, provider_ref=start.ref, current_period_end=period_end,
        )
        invoice = await self._record_charge(sub, plan.price_cents, plan.currency, f"checkout:{start.ref}") if start.paid else None
        await self._sync_tier(user_id)
        await self._commit()
        await self._deliver_receipt(invoice)
        return sub.status, start.redirect_url

    # --- webhooks ----------------------------------------------------------------------------------

    async def handle_webhook(self, headers: Mapping[str, str], body: bytes) -> str:
        """Verify, then apply, one processor notification.

        Returns:
            `applied`, or `duplicate` for a notification already handled.

        Raises:
            WebhookVerificationError: Not authentic; **nothing** is changed.
            UnknownSubscriptionError: Authentic, but about a subscription we do not know (yet).
        """
        event = self._provider.parse_webhook(headers, body)
        sub = await self._subs.get_by_ref(self._provider.name, event.provider_ref)
        if sub is None:
            raise UnknownSubscriptionError(event.provider_ref)
        if not await self._subs.mark_event_seen(self._provider.name, event.event_id):
            return "duplicate"
        invoice = await self._apply(sub, event)
        await self._commit()
        await self._deliver_receipt(invoice)
        return "applied"

    async def _apply(self, sub: SubscriptionRecord, event: BillingEvent) -> InvoiceRecord | None:
        """Apply one verified event. Returns the invoice it created, if it was a charge (its receipt is sent after commit)."""
        plan = self._settings.plans.get(sub.plan)
        invoice: InvoiceRecord | None = None
        if event.kind in ("activated", "renewed"):
            period_end = event.period_end or self._now() + timedelta(days=plan.period_days if plan else 30)
            # An `activated` for a subscription that already took payment at checkout is the same charge, not a new one.
            charged = event.kind == "renewed" or sub.status is SubscriptionStatus.PENDING
            await self._subs.update(sub.id, status=SubscriptionStatus.ACTIVE, current_period_end=period_end)
            if charged and plan is not None:
                invoice = await self._record_charge(
                    sub, event.amount_cents if event.amount_cents is not None else plan.price_cents,
                    event.currency or plan.currency, f"event:{event.event_id}",
                )
            if sub.cancel_at_period_end and event.kind == "renewed":
                logger.error("a CANCELLED subscription was charged again: refund needed (subscription %s)", sub.id)
        elif event.kind == "payment_failed":
            await self._subs.update(sub.id, status=SubscriptionStatus.PAST_DUE)
        elif event.kind == "cancelled":
            await self._subs.update(sub.id, cancel_at_period_end=True)
        else:  # expired, chargeback: access ends now (a chargeback must never leave paid access behind)
            await self._subs.update(sub.id, status=SubscriptionStatus.EXPIRED)
            if event.kind == "chargeback":
                disputed = await self._subs.latest_paid_invoice(sub.id)
                if disputed is not None:
                    await self._subs.set_invoice_status(disputed.id, "disputed")
        if sub.user_id is not None:
            await self._sync_tier(sub.user_id)
        return invoice

    # --- charges and receipts ----------------------------------------------------------------------

    async def _record_charge(self, sub: SubscriptionRecord, amount_cents: int, currency: str, charge_ref: str) -> InvoiceRecord | None:
        """Record one charge (once) and return the invoice if it is new."""
        invoice, created = await self._subs.add_invoice(
            user_id=sub.user_id, subscription_id=sub.id, plan=sub.plan, amount_cents=amount_cents, currency=currency,
            descriptor=self._settings.billing_descriptor, charge_ref=charge_ref,
        )
        return invoice if created else None

    async def _deliver_receipt(self, invoice: InvoiceRecord | None) -> None:
        """Email the receipt for a charge. Best effort: a failure is logged and retried by the sweep, and never fails the charge."""
        if invoice is None or invoice.user_id is None or invoice.receipt_sent_at is not None:
            return
        try:
            email = await self._subs.user_email(invoice.user_id)
            if email is None:
                return
            plan = self._settings.plans.get(invoice.plan)
            sub = await self._subs.current_for_user(invoice.user_id)
            subject, body = build_receipt(
                invoice, plan.name if plan else invoice.plan, sub.current_period_end if sub else None, "AI Companion"
            )
            await self._mailer.send(email, subject, body)
            await self._subs.mark_receipt_sent(invoice.id)
            await self._commit()
        except EmailError as exc:
            logger.error("receipt NOT sent for invoice %s: %s", invoice.id, exc)
        except Exception as exc:  # noqa: BLE001 - a receipt must never fail the charge it describes
            logger.error("receipt NOT sent for invoice %s: %s", invoice.id, type(exc).__name__)

    async def retry_unsent_receipts(self) -> int:
        """Send receipts that never went out (run from cron). Returns how many were sent."""
        sent = 0
        for invoice in await self._subs.list_unsent_receipts():
            await self._deliver_receipt(invoice)
            sent += 1
        return sent

    async def invoices(self, user_id: UUID) -> list[InvoicePublic]:
        """The user's billing history, newest first."""
        return [
            InvoicePublic(
                id=i.id, plan=i.plan, amount_cents=i.amount_cents, currency=i.currency, descriptor=i.descriptor,
                status=i.status, created_at=i.created_at,
            )
            for i in await self._subs.list_invoices(user_id)
        ]

    # --- cancelling --------------------------------------------------------------------------------

    async def cancel(self, user_id: UUID) -> None:
        """Cancel renewal. The user keeps the plan until the end of the period they paid for.

        Recorded **locally first**, so it takes effect for the user at once and survives a processor outage:
        if the processor cannot be told, `provider_cancel_pending` stays set and `retry_provider_cancellations`
        tells it later. Being unable to cancel is what turns customers into chargebacks.

        Raises:
            NoSubscriptionError: There is nothing to cancel.
        """
        await self.expire_lapsed(user_id)
        sub = await self._subs.current_for_user(user_id)
        if sub is None or sub.status not in LIVE:
            raise NoSubscriptionError(str(user_id))
        if sub.cancel_at_period_end:
            return  # already cancelled: idempotent
        await self._subs.update(sub.id, cancel_at_period_end=True, provider_cancel_pending=True)
        await self._commit()
        await self._tell_provider_to_cancel(sub)

    async def _tell_provider_to_cancel(self, sub: SubscriptionRecord) -> None:
        try:
            await self._provider.cancel(sub.provider_ref)
        except Exception as exc:  # noqa: BLE001 - the cancellation is already safely recorded; the sweep retries
            logger.error("processor not told of cancellation for %s (will retry): %s", sub.id, type(exc).__name__)
            return
        await self._subs.update(sub.id, provider_cancel_pending=False)
        await self._commit()

    async def end_for_account_deletion(self, user_id: UUID) -> None:
        """Stop every subscription of a user who is deleting their account, including an unpaid checkout.

        A deleted account must never be charged again, and a pending checkout paid *after* deletion would
        otherwise take money for nothing. Each is flagged cancelled and the processor is told (or the sweep
        will tell it): the rows outlive the account (`user_id` goes NULL) for exactly this and for tax.
        Does not commit: the caller deletes the account in the same transaction.
        """
        for sub in await self._subs.list_unexpired_for_user(user_id):
            await self._subs.update(sub.id, cancel_at_period_end=True, provider_cancel_pending=True)
            try:
                await self._provider.cancel(sub.provider_ref)
                await self._subs.update(sub.id, provider_cancel_pending=False)
            except Exception as exc:  # noqa: BLE001 - recorded as pending; the sweep tells the processor later
                logger.error("processor not told of cancellation for %s (will retry): %s", sub.id, type(exc).__name__)

    async def retry_provider_cancellations(self) -> int:
        """Tell the processor about cancellations it has not heard yet (run from cron). Returns how many succeeded."""
        done = 0
        for sub in await self._subs.list_pending_provider_cancellations():
            await self._tell_provider_to_cancel(sub)
            done += 1
        return done

    async def resume(self, user_id: UUID) -> None:
        """Undo a cancellation made earlier in the same paid period.

        Raises:
            NoSubscriptionError: There is no cancelled subscription to resume.
            BillingUnavailableError: The processor could not be reached (the cancellation stays).
        """
        await self.expire_lapsed(user_id)
        sub = await self._subs.current_for_user(user_id)
        if sub is None or sub.status not in LIVE or not sub.cancel_at_period_end:
            raise NoSubscriptionError(str(user_id))
        if not sub.provider_cancel_pending:  # the processor was told, so it must be told again
            try:
                await self._provider.resume(sub.provider_ref)
            except Exception as exc:  # noqa: BLE001
                logger.error("processor could not resume %s: %s", sub.id, type(exc).__name__)
                raise BillingUnavailableError("could not reach the payment provider") from None
        await self._subs.update(sub.id, cancel_at_period_end=False, provider_cancel_pending=False)
        await self._commit()

    # --- lapsing -----------------------------------------------------------------------------------

    async def expire_lapsed(self, user_id: UUID) -> None:
        """End this user's subscription if its paid access has run out, then fix their tier."""
        sub = await self._subs.current_for_user(user_id)
        if sub is not None and self._lapsed(sub):
            await self._subs.update(sub.id, status=SubscriptionStatus.EXPIRED)
            await self._sync_tier(user_id)
            await self._commit()

    async def sweep_expired(self) -> int:
        """End every subscription whose access has run out (run from cron: `scripts/billing_sweep.py`)."""
        ended = 0
        for sub in await self._subs.list_period_ended(self._now()):
            if self._lapsed(sub):
                await self._subs.update(sub.id, status=SubscriptionStatus.EXPIRED)
                if sub.user_id is not None:
                    await self._sync_tier(sub.user_id)
                ended += 1
        if ended:
            await self._commit()
        return ended

    def _lapsed(self, sub: SubscriptionRecord) -> bool:
        """Whether paid access has run out. A cancelled subscription ends at its period end; any other gets the
        grace period past it (a renewal webhook may simply be late), so a lost webhook cannot give free access forever."""
        if sub.status not in LIVE or sub.current_period_end is None:
            return False
        grace = timedelta(days=self._settings.past_due_grace_days)
        end = sub.current_period_end if sub.cancel_at_period_end else sub.current_period_end + grace
        return self._now() >= end

    async def _sync_tier(self, user_id: UUID) -> None:
        tier = await self._tier_of(user_id)
        await self._subs.set_user_tier(user_id, tier)
