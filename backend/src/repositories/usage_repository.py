"""Persistence for usage events."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_session_factory
from src.models.usage import UsageEvent, UsageRecord, UserCost, WindowUsage
from src.repositories.orm import UsageEventRow, UserRow


class UsageRepository:
    """Append-only usage events, and the queries over them."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to use.
        """
        self._session = session

    async def add(self, event: UsageEvent) -> UsageRecord:
        """Record one generation."""
        row = UsageEventRow(
            user_id=event.user_id,
            session_id=event.session_id,
            kind=event.kind,
            model_id=event.model_id,
            input_tokens=event.input_tokens,
            output_tokens=event.output_tokens,
            units=event.units,
            cost_micros=event.cost_micros,
            priced=event.priced,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return UsageRecord.model_validate(row)

    async def window_usage(self, user_id: UUID, since: datetime) -> WindowUsage:
        """What one user has used since `since`: **one query**, so enforcing a limit adds a single round trip.

        Args:
            user_id: The user.
            since: Start of the rolling window.
        """
        row = (
            await self._session.execute(
                select(
                    func.count().filter(UsageEventRow.kind == "chat").label("messages"),
                    func.count().filter(UsageEventRow.kind == "image").label("images"),
                    func.count().filter(UsageEventRow.kind == "video").label("videos"),
                    func.coalesce(func.sum(UsageEventRow.cost_micros), 0).label("cost"),
                    func.min(UsageEventRow.created_at).label("oldest"),
                ).where(UsageEventRow.user_id == user_id, UsageEventRow.created_at >= since)
            )
        ).one()
        return WindowUsage(
            messages=int(row.messages), images=int(row.images), videos=int(row.videos),
            cost_micros=int(row.cost), oldest_at=row.oldest,
        )

    async def free_cost_micros(self, since: datetime, paid_tiers: list[str]) -> int:
        """What everyone without a paid plan cost together since `since`: **one query**.

        Usage with no user counts as free: guests, and deleted accounts whose tier is no longer known.

        Args:
            since: Start of the window.
            paid_tiers: Tiers whose usage does not count.
        """
        paid = select(UserRow.id).where(UserRow.tier.in_(paid_tiers))
        total = await self._session.scalar(
            select(func.coalesce(func.sum(UsageEventRow.cost_micros), 0)).where(
                UsageEventRow.created_at >= since,
                or_(UsageEventRow.user_id.is_(None), UsageEventRow.user_id.not_in(paid)),
            )
        )
        return int(total or 0)

    async def cost_by_user(self, start: datetime, end: datetime, *, user_id: UUID | None = None) -> list[UserCost]:
        """Cost per user and kind for `[start, end)`: **one query** (the S4.2.1 acceptance criterion).

        Args:
            start: Inclusive lower bound.
            end: Exclusive upper bound.
            user_id: Restrict to one user; `None` returns everyone, most expensive first.
        """
        query = (
            select(
                UsageEventRow.user_id,
                UsageEventRow.kind,
                func.count().label("events"),
                func.coalesce(func.sum(UsageEventRow.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(UsageEventRow.output_tokens), 0).label("output_tokens"),
                func.coalesce(func.sum(UsageEventRow.units), 0).label("units"),
                func.coalesce(func.sum(UsageEventRow.cost_micros), 0).label("cost_micros"),
                func.coalesce(func.sum(case((UsageEventRow.priced.is_(False), 1), else_=0)), 0).label("unpriced"),
            )
            .where(UsageEventRow.created_at >= start, UsageEventRow.created_at < end)
            .group_by(UsageEventRow.user_id, UsageEventRow.kind)
            .order_by(func.sum(UsageEventRow.cost_micros).desc())
        )
        if user_id is not None:
            query = query.where(UsageEventRow.user_id == user_id)
        rows = (await self._session.execute(query)).all()
        return [
            UserCost(
                user_id=r.user_id, kind=r.kind, events=int(r.events), input_tokens=int(r.input_tokens),
                output_tokens=int(r.output_tokens), units=int(r.units), cost_micros=int(r.cost_micros),
                unpriced_events=int(r.unpriced),
            )
            for r in rows
        ]


class UsageUnitOfWork:
    """The repository plus its transaction, independent of the request's."""

    def __init__(self, session: AsyncSession) -> None:
        """Wrap a session."""
        self._session = session
        self.events = UsageRepository(session)

    async def commit(self) -> None:
        """Commit this unit of work's transaction."""
        await self._session.commit()


def usage_scope() -> Callable[[], AbstractAsyncContextManager[UsageUnitOfWork]]:
    """Build a factory of independent units of work: usage is recorded in its own transaction, so it is kept
    even for an anonymous chat, and a failure to record never disturbs the response."""

    @asynccontextmanager
    async def scope() -> AsyncIterator[UsageUnitOfWork]:
        async with get_session_factory()() as session:
            try:
                yield UsageUnitOfWork(session)
            except Exception:
                await session.rollback()
                raise

    return scope
