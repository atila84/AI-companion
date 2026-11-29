"""Persistence for subscriptions and processed billing events."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.models.billing import SubscriptionRecord, SubscriptionStatus
from src.repositories.orm import BillingEventRow, SubscriptionRow, UserRow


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
