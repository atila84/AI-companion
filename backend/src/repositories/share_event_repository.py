"""Persistence for share events (S5.4): views, copies and reports of shared characters. Never text."""

from collections import defaultdict
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.share import ReportReason, ShareEventKind, ShareReport, SuspendedShare
from src.repositories.orm import PersonaRow, ShareEventRow


class ShareEventRepository:
    """Append-only: events are written and counted, never edited by the application."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to write through; the caller commits.
        """
        self._session = session

    async def add(
        self,
        kind: ShareEventKind,
        persona_id: UUID,
        user_id: UUID | None,
        *,
        new_account: bool = False,
        reason: ReportReason | None = None,
    ) -> None:
        """Record one event. A `reason` is required for a report and refused for anything else (by the database)."""
        self._session.add(
            ShareEventRow(kind=kind, persona_id=persona_id, user_id=user_id, new_account=new_account, reason=reason)
        )
        await self._session.flush()

    async def has_reported(self, persona_id: UUID, user_id: UUID) -> bool:
        """Whether this person has already reported this character."""
        result = await self._session.execute(
            select(func.count()).where(
                ShareEventRow.persona_id == persona_id, ShareEventRow.user_id == user_id, ShareEventRow.kind == "report"
            )
        )
        return bool(result.scalar_one())

    async def reports_since(self, persona_id: UUID, since: datetime | None) -> int:
        """How many reports a character has had since `since` (all of them when `None`)."""
        query = select(func.count()).where(ShareEventRow.persona_id == persona_id, ShareEventRow.kind == "report")
        if since is not None:
            query = query.where(ShareEventRow.occurred_at > since)
        return int((await self._session.execute(query)).scalar_one())

    async def report(self, start: datetime, end: datetime) -> ShareReport:
        """Totals for `[start, end)`, in a single query.

        Args:
            start: Inclusive start (UTC).
            end: Exclusive end (UTC).
        """
        rows = await self._session.execute(
            select(ShareEventRow.kind, ShareEventRow.reason, ShareEventRow.new_account, func.count())
            .where(ShareEventRow.occurred_at >= start, ShareEventRow.occurred_at < end)
            .group_by(ShareEventRow.kind, ShareEventRow.reason, ShareEventRow.new_account)
        )
        views = copies = new = 0
        reports: dict[str, int] = defaultdict(int)
        for kind, reason, new_account, count in rows.all():
            if kind == "view":
                views += count
            elif kind == "copy":
                copies += count
                new += count if new_account else 0
            else:
                reports[reason] += count
        return ShareReport(views=views, copies=copies, copies_by_new_accounts=new, reports=dict(reports))

    async def suspended(self) -> list[SuspendedShare]:
        """Characters whose sharing is suspended, oldest first, with their reports since the last review."""
        personas = (
            await self._session.execute(
                select(PersonaRow.id, PersonaRow.share_suspended_at, PersonaRow.share_reviewed_at)
                .where(PersonaRow.share_suspended_at.is_not(None))
                .order_by(PersonaRow.share_suspended_at)
            )
        ).all()
        found: list[SuspendedShare] = []
        for persona_id, suspended_at, reviewed_at in personas:
            query = (
                select(ShareEventRow.reason, func.count())
                .where(ShareEventRow.persona_id == persona_id, ShareEventRow.kind == "report")
                .group_by(ShareEventRow.reason)
            )
            if reviewed_at is not None:
                query = query.where(ShareEventRow.occurred_at > reviewed_at)
            counts = {reason: count for reason, count in (await self._session.execute(query)).all()}
            found.append(SuspendedShare(persona_id=persona_id, suspended_at=suspended_at, reports=counts))
        return found
