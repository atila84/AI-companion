"""Persistence for crisis-intervention records."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_session_factory
from src.models.crisis_event import CrisisEvent, CrisisEventRecord, CrisisReport
from src.repositories.orm import CrisisEventRow


class CrisisEventRepository:
    """Append-only: events are written and counted, never edited or deleted by the application."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to write through.
        """
        self._session = session

    async def add(self, event: CrisisEvent) -> CrisisEventRecord:
        """Record one intervention."""
        row = CrisisEventRow(
            user_id=event.context.user_id,
            session_id=event.context.session_id,
            source=event.source,
            level=event.level,
            category=event.category,
            signals=list(event.signals),
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return CrisisEventRecord.model_validate(row)

    async def list_for_user(self, user_id: UUID) -> list[CrisisEventRecord]:
        """The user's own events, oldest first (for the data export). Holds no message text."""
        result = await self._session.execute(
            select(CrisisEventRow).where(CrisisEventRow.user_id == user_id).order_by(CrisisEventRow.occurred_at)
        )
        return [CrisisEventRecord.model_validate(r) for r in result.scalars().all()]

    async def report(self, start: datetime, end: datetime) -> CrisisReport:
        """Count interventions in `[start, end)`.

        Args:
            start: Inclusive lower bound.
            end: Exclusive upper bound.
        """
        window = (CrisisEventRow.occurred_at >= start, CrisisEventRow.occurred_at < end)
        total = (await self._session.execute(select(func.count()).select_from(CrisisEventRow).where(*window))).scalar() or 0
        level = func.coalesce(CrisisEventRow.level, "model_reply").label("level")
        category = func.coalesce(CrisisEventRow.category, "ungraded").label("category")
        by_level_rows = await self._session.execute(select(level, func.count()).where(*window).group_by(level))
        by_category_rows = await self._session.execute(select(category, func.count()).where(*window).group_by(category))
        distinct = (
            await self._session.execute(select(func.count(func.distinct(CrisisEventRow.user_id))).where(*window))
        ).scalar() or 0
        return CrisisReport(
            start=start,
            end=end,
            total=int(total),
            by_level={k: int(v) for k, v in by_level_rows.all()},
            by_category={k: int(v) for k, v in by_category_rows.all()},
            distinct_users=int(distinct),
        )


class CrisisEventUnitOfWork:
    """The repository plus its transaction, for writes that must not depend on the request's."""

    def __init__(self, session: AsyncSession) -> None:
        """Wrap a session."""
        self._session = session
        self.events = CrisisEventRepository(session)

    async def commit(self) -> None:
        """Commit this unit of work's transaction."""
        await self._session.commit()


def crisis_scope() -> Callable[[], AbstractAsyncContextManager[CrisisEventUnitOfWork]]:
    """Build a factory of independent units of work.

    A crisis record has its own session and transaction: it must be committed even if the request
    that triggered it never commits (an anonymous chat has no transaction of its own), and a failure
    to write it must never disturb the request.
    """

    @asynccontextmanager
    async def scope() -> AsyncIterator[CrisisEventUnitOfWork]:
        async with get_session_factory()() as session:
            try:
                yield CrisisEventUnitOfWork(session)
            except Exception:
                await session.rollback()
                raise

    return scope
