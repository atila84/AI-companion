"""Subscriptions (S4.1.2): webhook signing, what a tier unlocks, and the subscription lifecycle."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from src.config import Plan, Settings
from src.models.billing import BillingEvent, CheckoutStart, InvoiceRecord, SubscriptionRecord, SubscriptionStatus
from tests.conftest import TEST_ENCRYPTION_KEY
from src.services.billing import signing
from src.services.billing.base import BillingUnavailableError, WebhookVerificationError
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.email.mailer import ConsoleMailer
from src.services.billing.providers import DevStubProvider, NoProvider, build_billing_provider
from src.services.billing.service import (
    AlreadySubscribedError, BillingService, NoSubscriptionError, PlanNotFoundError, UnknownSubscriptionError,
)

SECRET = SecretStr("whsec_test_secret")
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
ADA = uuid.uuid4()
LIVE_STATES = (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE)


def settings(**over: object) -> Settings:
    base = dict(anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x", message_encryption_keys=TEST_ENCRYPTION_KEY,
                billing_provider="dev_stub", billing_webhook_secret=SECRET)
    return Settings(_env_file=None, **(base | over))  # type: ignore[arg-type]


# --- webhook signatures ---------------------------------------------------------------------------------------------


def signed(body: bytes, ts: int | None = None, secret: SecretStr = SECRET) -> dict[str, str]:
    ts = int(NOW.timestamp()) if ts is None else ts
    return {"X-Billing-Signature": signing.sign(secret, body, ts), "X-Billing-Timestamp": str(ts)}


def test_a_correctly_signed_fresh_webhook_verifies() -> None:
    body = b'{"x":1}'
    signing.verify(SECRET, signed(body), body, now=NOW.timestamp())


@pytest.mark.parametrize(
    ("mutate", "why"),
    [
        (lambda h, b: (h, b'{"x":2}'), "body tampered"),
        (lambda h, b: ({**h, "X-Billing-Signature": "sha256=" + "0" * 64}, b), "wrong signature"),
        (lambda h, b: ({k: v for k, v in h.items() if k != "X-Billing-Signature"}, b), "no signature"),
        (lambda h, b: ({k: v for k, v in h.items() if k != "X-Billing-Timestamp"}, b), "no timestamp"),
        (lambda h, b: ({**h, "X-Billing-Timestamp": "soon"}, b), "malformed timestamp"),
        (lambda h, b: (signed(b, ts=int(NOW.timestamp()) - 3600), b), "stale (a replayed capture)"),
        (lambda h, b: (signed(b, ts=int(NOW.timestamp()) + 3600), b), "from the future"),
        (lambda h, b: (signed(b, secret=SecretStr("someone-elses-secret")), b), "signed with another secret"),
    ],
)
def test_anything_not_authentic_is_rejected(mutate, why: str) -> None:  # noqa: ANN001
    body = b'{"x":1}'
    headers, new_body = mutate(signed(body), body)

    with pytest.raises(WebhookVerificationError):
        signing.verify(SECRET, headers, new_body, now=NOW.timestamp())


def test_with_no_secret_configured_nothing_is_ever_authentic() -> None:
    body = b"{}"
    for secret in (None, SecretStr("")):
        with pytest.raises(WebhookVerificationError):
            signing.verify(secret, signed(body), body, now=NOW.timestamp())


def test_header_names_are_case_insensitive() -> None:
    body = b"{}"
    headers = {k.lower(): v for k, v in signed(body).items()}
    signing.verify(SECRET, headers, body, now=NOW.timestamp())


# --- providers ------------------------------------------------------------------------------------------------------


def test_the_default_is_no_provider_and_a_name_picks_the_stub() -> None:
    assert isinstance(build_billing_provider(settings(billing_provider="none")), NoProvider)
    assert isinstance(build_billing_provider(settings()), DevStubProvider)


async def test_no_provider_cannot_take_payment_or_accept_a_webhook() -> None:
    provider = NoProvider()
    with pytest.raises(BillingUnavailableError):
        await provider.create_checkout(ADA, "companion", Plan(name="x", price_cents=1))
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(signed(b"{}"), b"{}")
    assert provider.available is False


def test_the_stub_decodes_a_signed_event_and_refuses_garbage() -> None:
    provider = DevStubProvider(settings())
    body = json.dumps({"event_id": "e1", "kind": "renewed", "provider_ref": "r1", "amount_cents": 900}).encode()
    event = provider.parse_webhook(signed(body, ts=int(datetime.now(timezone.utc).timestamp())), body)
    assert (event.kind, event.provider_ref, event.amount_cents) == ("renewed", "r1", 900)

    junk = b'{"kind": "gift-me-a-tier"}'
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(signed(junk, ts=int(datetime.now(timezone.utc).timestamp())), junk)


# --- what a tier unlocks --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "feature", "allowed"),
    [
        ("free", "media", False), ("free", "persona_authoring", False), ("free", "uncensored", False),
        ("companion", "media", True), ("companion", "persona_authoring", True),
        ("companion", "video", False), ("companion", "uncensored", False),
        ("intimate", "media", True), ("intimate", "video", True), ("intimate", "uncensored", True),
        ("mystery", "media", False),
    ],
)
def test_the_tier_matrix(tier: str, feature: str, allowed: bool) -> None:
    assert Entitlements.allows(tier, feature) is allowed


def test_a_refused_feature_names_the_cheapest_tier_that_has_it() -> None:
    gate = Entitlements(settings())

    with pytest.raises(UpgradeRequiredError) as media:
        gate.require("free", "media")
    with pytest.raises(UpgradeRequiredError) as video:
        gate.require("companion", "video")

    assert media.value.needed_tier == "companion" and video.value.needed_tier == "intimate"
    gate.require("intimate", "video")


def test_with_no_billing_configured_nothing_is_gated() -> None:
    """Nobody can subscribe, so gating would only lock everyone out of everything."""
    gate = Entitlements(settings(billing_provider="none"))

    assert gate.enforced is False
    gate.require("free", "uncensored")


# --- the lifecycle ---------------------------------------------------------------------------------------------------


class FakeSubs:
    def __init__(self) -> None:
        self.emails, self.invoices = {}, {}
        self.rows: dict[uuid.UUID, SubscriptionRecord] = {}
        self.tiers: dict[uuid.UUID, str] = {}
        self.seen: set[str] = set()

    async def add(self, *, user_id, plan, status, provider, provider_ref, current_period_end=None):  # noqa: ANN001, ANN201
        rec = SubscriptionRecord(
            id=uuid.uuid4(), user_id=user_id, plan=plan, status=status, provider=provider, provider_ref=provider_ref,
            current_period_end=current_period_end, cancel_at_period_end=False, created_at=NOW, updated_at=NOW,
        )
        self.rows[rec.id] = rec
        return rec

    async def get_by_ref(self, provider, provider_ref):  # noqa: ANN001, ANN201
        return next((r for r in self.rows.values() if (r.provider, r.provider_ref) == (provider, provider_ref)), None)

    async def current_for_user(self, user_id):  # noqa: ANN001, ANN201
        live = [r for r in self.rows.values() if r.user_id == user_id and r.status is not SubscriptionStatus.EXPIRED]
        return live[-1] if live else None

    async def update(self, sid, **changes):  # noqa: ANN001, ANN003, ANN201
        self.rows[sid] = self.rows[sid].model_copy(update=changes)
        return self.rows[sid]

    async def list_unexpired_for_user(self, user_id):  # noqa: ANN001, ANN201
        return [r for r in self.rows.values() if r.user_id == user_id and r.status is not SubscriptionStatus.EXPIRED]

    async def list_period_ended(self, now):  # noqa: ANN001, ANN201
        return [r for r in self.rows.values() if r.status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE)
                and r.current_period_end and r.current_period_end < now]

    async def set_user_tier(self, user_id, tier):  # noqa: ANN001, ANN201
        self.tiers[user_id] = tier

    async def mark_event_seen(self, provider, event_id):  # noqa: ANN001, ANN201
        if event_id in self.seen:
            return False
        self.seen.add(event_id)
        return True

    # --- invoices -----------------------------------------------------------------------------------------------

    emails: dict = {}
    invoices: dict = {}

    async def add_invoice(self, *, user_id, subscription_id, plan, amount_cents, currency, descriptor, charge_ref):  # noqa: ANN001, ANN201
        existing = next((i for i in self.invoices.values() if i.charge_ref == charge_ref), None)
        if existing:
            return existing, False
        rec = InvoiceRecord(
            id=uuid.uuid4(), user_id=user_id, subscription_id=subscription_id, plan=plan, amount_cents=amount_cents,
            currency=currency, descriptor=descriptor, status="paid", charge_ref=charge_ref, receipt_sent_at=None, created_at=NOW,
        )
        self.invoices[rec.id] = rec
        return rec, True

    async def list_invoices(self, user_id, limit=50):  # noqa: ANN001, ANN201
        return [i for i in self.invoices.values() if i.user_id == user_id][::-1]

    async def latest_paid_invoice(self, subscription_id):  # noqa: ANN001, ANN201
        paid = [i for i in self.invoices.values() if i.subscription_id == subscription_id and i.status == "paid"]
        return paid[-1] if paid else None

    async def set_invoice_status(self, invoice_id, status):  # noqa: ANN001, ANN201
        self.invoices[invoice_id] = self.invoices[invoice_id].model_copy(update={"status": status})

    async def mark_receipt_sent(self, invoice_id):  # noqa: ANN001, ANN201
        self.invoices[invoice_id] = self.invoices[invoice_id].model_copy(update={"receipt_sent_at": NOW})

    async def list_unsent_receipts(self, limit=100):  # noqa: ANN001, ANN201
        return [i for i in self.invoices.values() if i.receipt_sent_at is None and i.status == "paid" and i.user_id]

    async def list_pending_provider_cancellations(self):  # noqa: ANN201
        return [r for r in self.rows.values() if r.provider_cancel_pending and r.status is not SubscriptionStatus.EXPIRED]

    async def user_email(self, user_id):  # noqa: ANN001, ANN201
        return self.emails.get(user_id, "ada@example.com")


class Clock:
    def __init__(self) -> None:
        self.t = NOW

    def __call__(self) -> datetime:
        return self.t


class Provider(DevStubProvider):
    """The stub, optionally behaving like a hosted checkout that has not been paid yet."""

    def __init__(self, cfg: Settings, *, paid: bool = True) -> None:
        super().__init__(cfg)
        self.paid, self.counter = paid, 0

    async def create_checkout(self, user_id, plan_id, plan):  # noqa: ANN001, ANN201
        self.counter += 1
        return CheckoutStart(ref=f"ref-{self.counter}", redirect_url=None if self.paid else "https://pay.example/x", paid=self.paid)


class Commits:
    n = 0

    async def __call__(self) -> None:
        self.n += 1


def build(paid: bool = True, **over: object):  # noqa: ANN201
    cfg, subs, clock, commits = settings(**over), FakeSubs(), Clock(), Commits()
    provider = Provider(cfg, paid=paid)
    service = BillingService(subs, provider, cfg, commits, ConsoleMailer(), now=clock)  # type: ignore[arg-type]
    service.provider, service.mailer = provider, service._mailer  # type: ignore[attr-defined]
    return service, subs, clock, cfg


async def hook(service: BillingService, cfg: Settings, kind: str, ref: str, event_id: str | None = None, **extra: object) -> str:
    body = json.dumps({"event_id": event_id or str(uuid.uuid4()), "kind": kind, "provider_ref": ref, **extra}).encode()
    return await service.handle_webhook(signed(body, ts=int(datetime.now(timezone.utc).timestamp())), body)


async def test_paying_at_once_activates_the_plan_and_raises_the_tier() -> None:
    service, subs, _, _ = build(paid=True)

    state, url = await service.subscribe(ADA, "companion")

    assert (state, url) == (SubscriptionStatus.ACTIVE, None)
    assert subs.tiers[ADA] == "companion"
    status = await service.status(ADA)
    assert status.tier == "companion" and status.subscription is not None
    assert status.subscription.renews_at == NOW + timedelta(days=30) and status.available


async def test_a_hosted_checkout_stays_pending_and_gives_no_access_until_the_processor_says_paid() -> None:
    service, subs, _, cfg = build(paid=False)

    state, url = await service.subscribe(ADA, "intimate")

    assert (state, url) == (SubscriptionStatus.PENDING, "https://pay.example/x")
    assert subs.tiers[ADA] == "free", "an unpaid checkout unlocks nothing"
    assert (await service.status(ADA)).subscription is None

    assert await hook(service, cfg, "activated", "ref-1", amount_cents=1900) == "applied"
    assert subs.tiers[ADA] == "intimate" and (await service.status(ADA)).tier == "intimate"


async def test_unknown_plans_unavailable_billing_and_double_subscribing_are_refused() -> None:
    service, _, _, cfg = build()
    with pytest.raises(PlanNotFoundError):
        await service.subscribe(ADA, "platinum")
    await service.subscribe(ADA, "companion")
    with pytest.raises(AlreadySubscribedError):
        await service.subscribe(ADA, "intimate")

    off = BillingService(FakeSubs(), NoProvider(), settings(billing_provider="none"), Commits(), ConsoleMailer(), now=Clock())  # type: ignore[arg-type]
    with pytest.raises(BillingUnavailableError):
        await off.subscribe(ADA, "companion")
    assert (await off.status(ADA)).available is False


async def test_an_abandoned_checkout_is_replaced_not_left_behind() -> None:
    service, subs, _, _ = build(paid=False)
    await service.subscribe(ADA, "companion")

    await service.subscribe(ADA, "intimate")

    live = [r for r in subs.rows.values() if r.status is not SubscriptionStatus.EXPIRED]
    assert [r.plan for r in live] == ["intimate"]


async def test_renewal_extends_the_period_and_a_failed_renewal_keeps_access_for_the_grace_period() -> None:
    service, subs, clock, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "renewed", ref, period_end=(NOW + timedelta(days=60)).isoformat())
    assert (await service.status(ADA)).subscription.renews_at == NOW + timedelta(days=60)  # type: ignore[union-attr]

    await hook(service, cfg, "payment_failed", ref)
    status = await service.status(ADA)
    assert status.subscription.status is SubscriptionStatus.PAST_DUE and status.tier == "companion", "grace: still paid"  # type: ignore[union-attr]


async def test_a_cancelled_subscription_keeps_its_access_until_the_period_ends_then_lapses() -> None:
    service, subs, clock, cfg = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "cancelled", ref)
    assert (await service.status(ADA)).tier == "intimate", "paid for, so still theirs"
    assert (await service.status(ADA)).subscription.cancel_at_period_end is True  # type: ignore[union-attr]

    clock.t = NOW + timedelta(days=30, minutes=1)
    status = await service.status(ADA)

    assert status.tier == "free" and status.subscription is None and subs.tiers[ADA] == "free"


async def test_a_subscription_whose_renewal_never_arrives_cannot_give_free_access_forever() -> None:
    service, subs, clock, _ = build(past_due_grace_days=3)
    await service.subscribe(ADA, "companion")

    clock.t = NOW + timedelta(days=30, hours=1)  # just past the period: the renewal webhook may be late
    assert (await service.status(ADA)).tier == "companion"

    clock.t = NOW + timedelta(days=34)  # past the grace period too
    assert (await service.status(ADA)).tier == "free"


async def test_a_chargeback_ends_access_at_once() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "chargeback", ref)

    assert (await service.status(ADA)).tier == "free" and subs.tiers[ADA] == "free"


async def test_a_redelivered_webhook_changes_nothing_the_second_time() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    first = await hook(service, cfg, "chargeback", ref, event_id="evt-1")
    subs.rows = {k: v.model_copy(update={"status": SubscriptionStatus.ACTIVE}) for k, v in subs.rows.items()}  # state restored
    second = await hook(service, cfg, "chargeback", ref, event_id="evt-1")

    assert (first, second) == ("applied", "duplicate")
    assert next(iter(subs.rows.values())).status is SubscriptionStatus.ACTIVE, "the duplicate was not applied"


async def test_an_unsigned_webhook_changes_nothing() -> None:
    service, subs, _, _ = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref
    body = json.dumps({"event_id": "evil", "kind": "chargeback", "provider_ref": ref}).encode()

    with pytest.raises(WebhookVerificationError):
        await service.handle_webhook({}, body)
    with pytest.raises(WebhookVerificationError):
        await service.handle_webhook({"X-Billing-Signature": "sha256=00", "X-Billing-Timestamp": "1"}, body)

    assert (await service.status(ADA)).tier == "intimate" and "evil" not in subs.seen


async def test_a_signed_webhook_about_an_unknown_subscription_is_refused_so_the_processor_retries() -> None:
    service, subs, _, cfg = build()

    with pytest.raises(UnknownSubscriptionError):
        await hook(service, cfg, "activated", "no-such-ref", event_id="e-early")

    assert "e-early" not in subs.seen, "not marked handled, so the redelivery is applied"


async def test_the_sweep_ends_every_lapsed_subscription() -> None:
    service, subs, clock, _ = build()
    other = uuid.uuid4()
    await service.subscribe(ADA, "companion")
    await service.subscribe(other, "intimate")
    clock.t = NOW + timedelta(days=40)

    ended = await service.sweep_expired()

    assert ended == 2 and subs.tiers[ADA] == subs.tiers[other] == "free"


async def test_the_plans_are_listed_cheapest_first_with_what_they_unlock() -> None:
    service, _, _, _ = build()

    plans = service.plans()

    assert [p.id for p in plans] == ["companion", "intimate"]
    assert (plans[0].price_cents, plans[1].price_cents) == (900, 1900)
    assert "video" not in plans[0].features and "video" in plans[1].features and "uncensored" in plans[1].features



# --- S4.1.3: receipts, the descriptor and cancelling ----------------------------------------------------------------

from src.services.billing.receipts import build_receipt, format_money  # noqa: E402
from src.services.email.mailer import EmailError  # noqa: E402


async def test_every_charge_gets_one_invoice_and_one_emailed_receipt_naming_the_descriptor() -> None:
    service, subs, _, cfg = build(paid=True)

    await service.subscribe(ADA, "companion")

    [invoice] = subs.invoices.values()
    assert (invoice.amount_cents, invoice.plan, invoice.descriptor, invoice.status) == (900, "companion", cfg.billing_descriptor, "paid")
    [(to, subject, body)] = service.mailer.sent  # type: ignore[attr-defined]
    assert to == "ada@example.com" and "USD 9.00" in subject
    assert cfg.billing_descriptor in body, "the exact statement descriptor, so the charge is recognised"
    assert "Plan & billing" in body and "Cancel subscription" in body, "and how to leave"
    assert invoice.receipt_sent_at is not None


async def test_a_renewal_is_a_new_charge_with_its_own_receipt() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "renewed", ref, amount_cents=1900)
    await hook(service, cfg, "renewed", ref, amount_cents=1900)

    assert [i.amount_cents for i in subs.invoices.values()] == [1900, 1900, 1900]
    assert len(service.mailer.sent) == 3  # type: ignore[attr-defined]


async def test_a_redelivered_charge_event_is_not_billed_or_receipted_twice() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "renewed", ref, event_id="evt-r", amount_cents=900)
    await hook(service, cfg, "renewed", ref, event_id="evt-r", amount_cents=900)

    assert len(subs.invoices) == 2 and len(service.mailer.sent) == 2  # type: ignore[attr-defined]


async def test_a_hosted_checkout_is_invoiced_once_when_the_processor_confirms_payment() -> None:
    service, subs, _, cfg = build(paid=False)
    await service.subscribe(ADA, "companion")
    assert subs.invoices == {}, "nothing is charged until the processor says so"

    await hook(service, cfg, "activated", "ref-1", event_id="e1", amount_cents=900)
    await hook(service, cfg, "activated", "ref-1", event_id="e2", amount_cents=900)

    assert len(subs.invoices) == 1, "a second `activated` for an already-active subscription is the same charge"


async def test_a_failed_receipt_never_fails_the_charge_and_is_retried_by_the_sweep(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    service, subs, _, _ = build()
    calls = {"n": 0}

    async def flaky(to: str, subject: str, body: str) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise EmailError("SMTPServerDisconnected")

    service._mailer.send = flaky  # type: ignore[method-assign]

    with caplog.at_level(logging.ERROR):
        state, _ = await service.subscribe(ADA, "companion")

    assert state is SubscriptionStatus.ACTIVE, "the user is subscribed even though the email failed"
    [invoice] = subs.invoices.values()
    assert invoice.receipt_sent_at is None and any("receipt NOT sent" in r.getMessage() for r in caplog.records)

    assert await service.retry_unsent_receipts() == 1
    assert next(iter(subs.invoices.values())).receipt_sent_at is not None and calls["n"] == 2


async def test_a_chargeback_marks_the_disputed_invoice() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "chargeback", ref)

    assert next(iter(subs.invoices.values())).status == "disputed"


async def test_billing_history_lists_charges_newest_first_with_their_descriptor() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    await hook(service, cfg, "renewed", next(iter(subs.rows.values())).provider_ref, amount_cents=900)

    history = await service.invoices(ADA)

    assert len(history) == 2 and all(h.descriptor == cfg.billing_descriptor for h in history)
    assert (await service.status(ADA)).descriptor == cfg.billing_descriptor


def test_the_receipt_text_is_complete() -> None:
    invoice = InvoiceRecord(
        id=uuid.uuid4(), user_id=ADA, subscription_id=uuid.uuid4(), plan="intimate", amount_cents=1900, currency="USD",
        descriptor="AICOMPANION*MEMBERSHIP", status="paid", charge_ref="x", receipt_sent_at=None, created_at=NOW,
    )

    subject, body = build_receipt(invoice, "Intimate", NOW + timedelta(days=30), "AI Companion")

    assert subject == "Your AI Companion receipt: USD 19.00"
    for needle in ("USD 19.00", "Intimate", "AICOMPANION*MEMBERSHIP", str(invoice.id), "Paid until: 01 July 2026", "one click", "do not recognise"):
        assert needle in body
    assert format_money(5, "EUR") == "EUR 0.05" and format_money(123456, "USD") == "USD 1,234.56"


async def test_cancelling_keeps_the_plan_until_the_period_ends_and_is_idempotent() -> None:
    service, subs, clock, _ = build()
    await service.subscribe(ADA, "intimate")

    await service.cancel(ADA)
    await service.cancel(ADA)

    status = await service.status(ADA)
    assert status.tier == "intimate" and status.subscription.cancel_at_period_end is True  # type: ignore[union-attr]
    clock.t = NOW + timedelta(days=30, minutes=1)
    assert (await service.status(ADA)).tier == "free"


async def test_the_processor_is_told_and_the_pending_flag_cleared() -> None:
    service, subs, _, _ = build()
    told: list[str] = []
    service.provider.cancel = lambda ref: _record(told, ref)  # type: ignore[attr-defined]
    await service.subscribe(ADA, "companion")

    await service.cancel(ADA)

    sub = next(iter(subs.rows.values()))
    assert told == [sub.provider_ref] and sub.provider_cancel_pending is False


async def _record(into: list, ref: str) -> None:  # noqa: ANN001
    into.append(ref)


async def test_a_processor_outage_never_loses_the_users_cancellation() -> None:
    service, subs, _, _ = build()
    attempts = {"n": 0}

    async def down(ref: str) -> None:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise BillingUnavailableError("processor down")

    service.provider.cancel = down  # type: ignore[attr-defined]
    await service.subscribe(ADA, "intimate")

    await service.cancel(ADA)

    sub = next(iter(subs.rows.values()))
    assert sub.cancel_at_period_end is True and sub.provider_cancel_pending is True, "recorded for the user at once"
    assert (await service.status(ADA)).subscription.cancel_at_period_end is True  # type: ignore[union-attr]

    assert await service.retry_provider_cancellations() == 1
    assert next(iter(subs.rows.values())).provider_cancel_pending is False and attempts["n"] == 2


async def test_cancelling_with_nothing_to_cancel_is_refused() -> None:
    service, _, _, _ = build()
    with pytest.raises(NoSubscriptionError):
        await service.cancel(ADA)


async def test_resuming_undoes_a_cancellation_and_needs_one_to_undo() -> None:
    service, subs, _, _ = build()
    with pytest.raises(NoSubscriptionError):
        await service.resume(ADA)
    await service.subscribe(ADA, "companion")
    with pytest.raises(NoSubscriptionError):
        await service.resume(ADA)  # not cancelled

    await service.cancel(ADA)
    await service.resume(ADA)

    sub = next(iter(subs.rows.values()))
    assert sub.cancel_at_period_end is False and sub.provider_cancel_pending is False


async def test_resuming_a_cancellation_the_processor_never_heard_about_needs_no_call_to_it() -> None:
    service, subs, _, _ = build()

    async def down(ref: str) -> None:
        raise BillingUnavailableError("down")

    service.provider.cancel = down  # type: ignore[attr-defined]
    service.provider.resume = down  # type: ignore[attr-defined]
    await service.subscribe(ADA, "companion")
    await service.cancel(ADA)  # recorded locally; the processor was never told

    await service.resume(ADA)  # so there is nothing to undo there

    assert next(iter(subs.rows.values())).cancel_at_period_end is False


async def test_resuming_when_the_processor_cannot_be_reached_keeps_the_cancellation() -> None:
    service, subs, _, _ = build()
    await service.subscribe(ADA, "companion")
    await service.cancel(ADA)

    async def down(ref: str) -> None:
        raise BillingUnavailableError("down")

    service.provider.resume = down  # type: ignore[attr-defined]
    with pytest.raises(BillingUnavailableError):
        await service.resume(ADA)

    assert next(iter(subs.rows.values())).cancel_at_period_end is True


async def test_a_cancelled_subscription_that_is_charged_again_is_flagged_for_a_refund(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    await service.cancel(ADA)
    ref = next(iter(subs.rows.values())).provider_ref

    with caplog.at_level(logging.ERROR):
        await hook(service, cfg, "renewed", ref, amount_cents=900)

    assert any("CANCELLED subscription was charged again" in r.getMessage() for r in caplog.records)


# --- ending subscriptions when an account is deleted (S6.1.1) ------------------------------------------------------


async def test_deleting_an_account_stops_every_subscription_including_an_unpaid_checkout() -> None:
    service, subs, _, _ = build(paid=False)
    told: list[str] = []
    service.provider.cancel = lambda ref: _record(told, ref)  # type: ignore[attr-defined]
    await service.subscribe(ADA, "companion")  # pending: nobody has paid yet

    await service.end_for_account_deletion(ADA)

    [sub] = subs.rows.values()
    assert sub.cancel_at_period_end is True and sub.provider_cancel_pending is False
    assert told == [sub.provider_ref], "so a payment made later cannot charge a person who no longer exists"


async def test_if_the_processor_cannot_be_told_the_cancellation_is_kept_for_the_sweep() -> None:
    service, subs, _, _ = build()

    async def down(ref: str) -> None:
        raise BillingUnavailableError("down")

    service.provider.cancel = down  # type: ignore[attr-defined]
    await service.subscribe(ADA, "intimate")

    await service.end_for_account_deletion(ADA)

    [sub] = subs.rows.values()
    assert sub.cancel_at_period_end is True and sub.provider_cancel_pending is True
    assert await service.retry_provider_cancellations() == 1


async def test_ending_for_deletion_with_no_subscription_is_a_quiet_no_op() -> None:
    service, subs, _, _ = build()
    await service.end_for_account_deletion(ADA)
    assert subs.rows == {}
