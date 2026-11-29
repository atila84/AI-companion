"""Persistence for session summaries. Encrypts the text; services see plaintext."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func as sa_func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.db import get_session_factory
from src.models.session_summary import SessionSummaryRecord
from src.repositories.encryption import ContentCipher
from src.repositories.message_repository import MessageRepository
from src.repositories.orm import ChatSessionRow, CompanionRow, MessageRow, SessionSummaryRow


class SessionSummaryRepository:
    """The rolling summary of each chat session."""

    def __init__(self, session: AsyncSession, cipher: ContentCipher) -> None:
        """Initialize the repository.

        Args:
            session: The session to read and write through.
            cipher: Encrypts summary text.
        """
        self._session = session
        self._cipher = cipher

    def _to_record(self, row: SessionSummaryRow) -> SessionSummaryRecord:
        return SessionSummaryRecord(
            id=row.id,
            session_id=row.session_id,
            companion_id=row.companion_id,
            summary=self._cipher.decrypt(row.summary_ciphertext),
            covers_from=row.covers_from,
            covers_to=row.covers_to,
            message_count=row.message_count,
            updated_at=row.updated_at,
        )

    async def get(self, session_id: UUID) -> SessionSummaryRecord | None:
        """Return a session's summary, or `None` if it has none yet."""
        result = await self._session.execute(select(SessionSummaryRow).where(SessionSummaryRow.session_id == session_id))
        row = result.scalar_one_or_none()
        return self._to_record(row) if row else None

    async def blank(self, session_ids: list[UUID]) -> int:
        """Erase the text of these sessions' summaries but keep their cursor.

        Used when the user forgets a fact: the summary of the chat it came from may restate
        it. The row stays (with empty text and the same `covers_to`) so the summarizer does
        not rebuild the summary from the very messages the user wanted forgotten.

        Returns:
            How many summaries were blanked.
        """
        if not session_ids:
            return 0
        result = await self._session.execute(
            update(SessionSummaryRow)
            .where(SessionSummaryRow.session_id.in_(session_ids))
            .values(summary_ciphertext=self._cipher.encrypt(""), updated_at=func.clock_timestamp())
        )
        await self._session.flush()
        return int(result.rowcount)

    async def memory_reset_at(self, companion_id: UUID) -> datetime | None:
        """When the user last wiped this companion's memory; nothing older may be summarised."""
        return (
            await self._session.execute(select(CompanionRow.memory_reset_at).where(CompanionRow.id == companion_id))
        ).scalar_one_or_none()

    async def memory_enabled(self, companion_id: UUID) -> bool:
        """Whether the user has memory switched on for this companion."""
        value = (
            await self._session.execute(select(CompanionRow.memory_enabled).where(CompanionRow.id == companion_id))
        ).scalar_one_or_none()
        return True if value is None else bool(value)

    async def upsert(
        self,
        *,
        session_id: UUID,
        companion_id: UUID,
        summary: str,
        covers_from: datetime,
        covers_to: datetime,
        message_count: int,
    ) -> SessionSummaryRecord:
        """Create or replace a session's summary.

        Args:
            session_id: The chat session.
            companion_id: Its companion.
            summary: Plaintext; encrypted here.
            covers_from: `created_at` of the first message covered.
            covers_to: `created_at` of the last message covered.
            message_count: Messages covered in total.

        Returns:
            The stored summary.
        """
        values = {
            "summary_ciphertext": self._cipher.encrypt(summary),
            "covers_from": covers_from,
            "covers_to": covers_to,
            "message_count": message_count,
            "updated_at": func.clock_timestamp(),
        }
        statement = (
            insert(SessionSummaryRow)
            .values(session_id=session_id, companion_id=companion_id, **values)
            .on_conflict_do_update(index_elements=[SessionSummaryRow.session_id], set_=values)
            .returning(SessionSummaryRow)
        )
        row = (await self._session.execute(statement)).scalar_one()
        await self._session.refresh(row)
        return self._to_record(row)

    async def list_recent_for_companion(
        self, companion_id: UUID, *, exclude: UUID | None, limit: int
    ) -> list[SessionSummaryRecord]:
        """Return a companion's most recently active session summaries, newest first.

        Args:
            companion_id: Whose sessions to read (a companion belongs to one user, so this is the ownership check).
            exclude: A session to leave out, normally the one being continued.
            limit: Most summaries to return.
        """
        query = (
            select(SessionSummaryRow)
            .where(SessionSummaryRow.companion_id == companion_id)
            .order_by(SessionSummaryRow.covers_to.desc())
            .limit(limit)
        )
        if exclude is not None:
            query = query.where(SessionSummaryRow.session_id != exclude)
        return [self._to_record(row) for row in (await self._session.execute(query)).scalars().all()]

    async def list_idle_unsummarized(
        self,
        companion_id: UUID,
        *,
        idle_before: datetime,
        exclude: UUID | None,
        min_messages: int,
        limit: int,
        reset_at: datetime | None = None,
    ) -> list[UUID]:
        """Find a companion's idle sessions that have enough unsummarised messages to be worth closing.

        Args:
            companion_id: Whose sessions to look at.
            idle_before: Only sessions whose last message is older than this.
            exclude: A session to skip (the one being used right now).
            min_messages: Sessions with fewer messages after their summary are not worth a model call.
            limit: Most sessions to return, most recently active first.
            reset_at: Messages older than this (a memory wipe) do not count as unsummarised.

        Returns:
            Session ids.
        """
        after_summary = or_(SessionSummaryRow.covers_to.is_(None), MessageRow.created_at > SessionSummaryRow.covers_to)
        if reset_at is not None:
            after_summary = and_(after_summary, MessageRow.created_at > reset_at)
        pending = (
            select(sa_func.count())
            .select_from(MessageRow)
            .where(MessageRow.session_id == ChatSessionRow.id, after_summary)
            .correlate(ChatSessionRow, SessionSummaryRow)
            .scalar_subquery()
        )
        query = (
            select(ChatSessionRow.id)
            .outerjoin(SessionSummaryRow, SessionSummaryRow.session_id == ChatSessionRow.id)
            .where(
                ChatSessionRow.companion_id == companion_id,
                ChatSessionRow.last_message_at < idle_before,
                pending >= min_messages,
            )
            .order_by(ChatSessionRow.last_message_at.desc())
            .limit(limit)
        )
        if exclude is not None:
            query = query.where(ChatSessionRow.id != exclude)
        return list((await self._session.execute(query)).scalars().all())


class SummaryUnitOfWork:
    """Messages and summaries in one transaction, for the background summarizer."""

    def __init__(self, session: AsyncSession, messages: MessageRepository, summaries: SessionSummaryRepository) -> None:
        """Bundle the repositories over one session."""
        self._session = session
        self.messages = messages
        self.summaries = summaries

    async def commit(self) -> None:
        """Commit this unit of work's transaction."""
        await self._session.commit()


def summary_scope(cipher: ContentCipher) -> Callable[[], AbstractAsyncContextManager[SummaryUnitOfWork]]:
    """Build a factory of independent units of work (background code cannot borrow the request's session).

    Args:
        cipher: Encrypts message and summary content.

    Returns:
        A zero-argument callable; each call yields a fresh unit of work that rolls back on error.
    """

    @asynccontextmanager
    async def scope() -> AsyncIterator[SummaryUnitOfWork]:
        async with get_session_factory()() as session:
            try:
                yield SummaryUnitOfWork(session, MessageRepository(session, cipher), SessionSummaryRepository(session, cipher))
            except Exception:
                await session.rollback()
                raise

    return scope
