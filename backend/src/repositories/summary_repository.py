"""Persistence for session summaries. Encrypts the text; services see plaintext."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.db import get_session_factory
from src.models.session_summary import SessionSummaryRecord
from src.repositories.encryption import ContentCipher
from src.repositories.message_repository import MessageRepository
from src.repositories.orm import SessionSummaryRow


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
