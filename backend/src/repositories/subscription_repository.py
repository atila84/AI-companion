"""Persistence for subscriptions and processed billing events."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.models.billing import InvoiceRecord, SubscriptionRecord, SubscriptionStatus
from src.repositories.orm import BillingEventRow, InvoiceRow, SubscriptionRow, UserRow


class SubscriptionRepository:
    """A user's subscriptions. Flushes, never commits: the caller owns the transaction."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to use.
        """
        self._session = session

    async def add(
        self,
        *,
        user_id: UUID,
        plan: str,
        status: SubscriptionStatus,
        provider: str,
        provider_ref: str,
        current_period_end: datetime | None = None,
    ) -> SubscriptionRecord:
        """Create a subscription."""
        row = SubscriptionRow(
            user_id=user_id, plan=plan, status=status.value, provider=provider, provider_ref=provider_ref,
            current_period_end=current_period_end,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return SubscriptionRecord.model_validate(row)

    async def get_by_ref(self, provider: str, provider_ref: str) -> SubscriptionRecord | None:
        """Find a subscription by the processor's reference."""
        row = (
            await self._session.execute(
                select(SubscriptionRow).where(SubscriptionRow.provider == provider, SubscriptionRow.provider_ref == provider_ref)
            )
        ).scalar_one_or_none()
        return SubscriptionRecord.model_validate(row) if row else None

    async def current_for_user(self, user_id: UUID) -> SubscriptionRecord | None:
        """The user's live subscription (pending, active or past due), newest first, or `None`."""
        row = (
            await self._session.execute(
                select(SubscriptionRow)
                .where(
                    SubscriptionRow.user_id == user_id,
                    SubscriptionRow.status.in_(["pending", "active", "past_due"]),
                )
                .order_by(SubscriptionRow.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return SubscriptionRecord.model_validate(row) if row else None

    async def update(self, subscription_id: UUID, **changes: object) -> SubscriptionRecord:
        """Apply column changes to one subscription."""
        changes.setdefault("updated_at", func.clock_timestamp())
        if isinstance(changes.get("status"), SubscriptionStatus):
            changes["status"] = changes["status"].value  # type: ignore[union-attr]
        await self._session.execute(update(SubscriptionRow).where(SubscriptionRow.id == subscription_id).values(**changes))
        await self._session.flush()
        row = await self._session.get(SubscriptionRow, subscription_id, populate_existing=True)
        assert row is not None
        return SubscriptionRecord.model_validate(row)

    async def list_period_ended(self, now: datetime) -> list[SubscriptionRecord]:
        """Live subscriptions whose paid period has ended (candidates for expiry; the service applies the grace rule)."""
        rows = (
            await self._session.execute(
                select(SubscriptionRow).where(
                    SubscriptionRow.status.in_(["active", "past_due"]),
                    SubscriptionRow.current_period_end.is_not(None),
                    SubscriptionRow.current_period_end < now,
                )
            )
        ).scalars().all()
        return [SubscriptionRecord.model_validate(r) for r in rows]

    async def set_user_tier(self, user_id: UUID, tier: str) -> None:
        """Set the tier mirrored onto the user (read on every request)."""
        await self._session.execute(update(UserRow).where(UserRow.id == user_id).values(tier=tier))
        await self._session.flush()

    async def mark_event_seen(self, provider: str, event_id: str) -> bool:
        """Record a webhook event as handled. Returns `False` if it had been handled before (a redelivery)."""
        result = await self._session.execute(
            insert(BillingEventRow).values(event_id=event_id, provider=provider).on_conflict_do_nothing(index_elements=["event_id"])
        )
        await self._session.flush()
        return bool(result.rowcount)

    # --- invoices and receipts ---------------------------------------------------------------------------

    async def add_invoice(
        self, *, user_id: UUID | None, subscription_id: UUID, plan: str, amount_cents: int, currency: str,
        descriptor: str, charge_ref: str,
    ) -> tuple[InvoiceRecord, bool]:
        """Record one charge, once. Returns the invoice and whether it was newly created (a redelivery is not)."""
        result = await self._session.execute(
            insert(InvoiceRow)
            .values(
                user_id=user_id, subscription_id=subscription_id, plan=plan, amount_cents=amount_cents,
                currency=currency, descriptor=descriptor, charge_ref=charge_ref,
            )
            .on_conflict_do_nothing(index_elements=["charge_ref"])
            .returning(InvoiceRow.id)
        )
        created = result.scalar_one_or_none() is not None
        row = (await self._session.execute(select(InvoiceRow).where(InvoiceRow.charge_ref == charge_ref))).scalar_one()
        return InvoiceRecord.model_validate(row), created

    async def list_invoices(self, user_id: UUID, limit: int = 50) -> list[InvoiceRecord]:
        """The user's charges, newest first."""
        rows = (
            await self._session.execute(
                select(InvoiceRow).where(InvoiceRow.user_id == user_id).order_by(InvoiceRow.created_at.desc()).limit(limit)
            )
        ).scalars().all()
        return [InvoiceRecord.model_validate(r) for r in rows]

    async def latest_paid_invoice(self, subscription_id: UUID) -> InvoiceRecord | None:
        """The most recent paid charge of a subscription (the one a chargeback disputes)."""
        row = (
            await self._session.execute(
                select(InvoiceRow)
                .where(InvoiceRow.subscription_id == subscription_id, InvoiceRow.status == "paid")
                .order_by(InvoiceRow.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return InvoiceRecord.model_validate(row) if row else None

    async def set_invoice_status(self, invoice_id: UUID, status: str) -> None:
        """Mark an invoice paid, disputed or refunded."""
        await self._session.execute(update(InvoiceRow).where(InvoiceRow.id == invoice_id).values(status=status))
        await self._session.flush()

    async def mark_receipt_sent(self, invoice_id: UUID) -> None:
        """Record that the receipt email went out."""
        await self._session.execute(
            update(InvoiceRow).where(InvoiceRow.id == invoice_id).values(receipt_sent_at=func.clock_timestamp())
        )
        await self._session.flush()

    async def list_unsent_receipts(self, limit: int = 100) -> list[InvoiceRecord]:
        """Paid invoices whose receipt has not gone out yet (a mail outage, or a crash after the charge)."""
        rows = (
            await self._session.execute(
                select(InvoiceRow)
                .where(InvoiceRow.receipt_sent_at.is_(None), InvoiceRow.status == "paid", InvoiceRow.user_id.is_not(None))
                .order_by(InvoiceRow.created_at)
                .limit(limit)
            )
        ).scalars().all()
        return [InvoiceRecord.model_validate(r) for r in rows]

    async def list_all_for_user(self, user_id: UUID) -> list[SubscriptionRecord]:
        """Every subscription the user has had, oldest first (for the data export)."""
        rows = (
            await self._session.execute(
                select(SubscriptionRow).where(SubscriptionRow.user_id == user_id).order_by(SubscriptionRow.created_at)
            )
        ).scalars().all()
        return [SubscriptionRecord.model_validate(r) for r in rows]

    async def list_unexpired_for_user(self, user_id: UUID) -> list[SubscriptionRecord]:
        """Every subscription of the user that has not ended, including an unpaid pending checkout."""
        rows = (
            await self._session.execute(
                select(SubscriptionRow).where(
                    SubscriptionRow.user_id == user_id, SubscriptionRow.status.in_(["pending", "active", "past_due"])
                )
            )
        ).scalars().all()
        return [SubscriptionRecord.model_validate(r) for r in rows]

    async def list_pending_provider_cancellations(self) -> list[SubscriptionRecord]:
        """Cancellations the user made that the processor has not yet been told about."""
        rows = (
            await self._session.execute(
                select(SubscriptionRow).where(SubscriptionRow.provider_cancel_pending.is_(True), SubscriptionRow.status.in_(["pending", "active", "past_due"]))
            )
        ).scalars().all()
        return [SubscriptionRecord.model_validate(r) for r in rows]

    async def user_email(self, user_id: UUID) -> str | None:
        """The user's email address, for the receipt."""
        return (await self._session.execute(select(UserRow.email).where(UserRow.id == user_id))).scalar_one_or_none()
