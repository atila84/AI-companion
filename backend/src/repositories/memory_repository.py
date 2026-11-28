"""Persistence for memory facts. Encrypts `key` and `value`; services see plaintext."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_session_factory
from src.models.memory import Category, MemoryFactRecord
from src.repositories.encryption import ContentCipher
from src.repositories.orm import MemoryFactRow


class MemoryRepository:
    """A companion's facts about its user."""

    def __init__(self, session: AsyncSession, cipher: ContentCipher) -> None:
        """Initialize the repository.

        Args:
            session: The session to read and write through.
            cipher: Encrypts fact keys and values.
        """
        self._session = session
        self._cipher = cipher

    def _to_record(self, row: MemoryFactRow) -> MemoryFactRecord:
        return MemoryFactRecord(
            id=row.id,
            companion_id=row.companion_id,
            category=row.category,  # type: ignore[arg-type]
            key=self._cipher.decrypt(row.key_ciphertext),
            value=self._cipher.decrypt(row.value_ciphertext),
            confidence=row.confidence,
            source_message_id=row.source_message_id,
            pinned=row.pinned,
            user_edited=row.user_edited,
            superseded_by=row.superseded_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def add(
        self,
        *,
        companion_id: UUID,
        category: Category,
        key: str,
        value: str,
        confidence: float,
        source_message_id: UUID | None,
    ) -> MemoryFactRecord:
        """Store one fact.

        Args:
            companion_id: The companion that learned it.
            category: Coarse grouping.
            key: Short label; encrypted here.
            value: The fact; encrypted here.
            confidence: Extraction certainty, 0 to 1.
            source_message_id: The message it came from.

        Returns:
            The stored fact, decrypted.
        """
        row = MemoryFactRow(
            companion_id=companion_id,
            category=category,
            key_ciphertext=self._cipher.encrypt(key),
            value_ciphertext=self._cipher.encrypt(value),
            confidence=confidence,
            source_message_id=source_message_id,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_record(row)

    async def list_current(self, companion_id: UUID) -> list[MemoryFactRecord]:
        """Return a companion's live facts (not superseded), oldest first."""
        result = await self._session.execute(
            select(MemoryFactRow)
            .where(MemoryFactRow.companion_id == companion_id, MemoryFactRow.superseded_by.is_(None))
            .order_by(MemoryFactRow.created_at, MemoryFactRow.id)
        )
        return [self._to_record(row) for row in result.scalars().all()]


class MemoryUnitOfWork:
    """A fact repository plus the transaction it belongs to.

    Background work cannot borrow the request's session (it may be closed by
    the time the task runs), so it opens its own through this.
    """

    def __init__(self, session: AsyncSession, facts: MemoryRepository) -> None:
        self._session = session
        self.facts = facts

    async def commit(self) -> None:
        """Commit this unit of work's transaction."""
        await self._session.commit()


def memory_scope(cipher: ContentCipher):  # noqa: ANN201 - returns a callable producing an async context manager
    """Build a factory of independent memory units of work.

    Args:
        cipher: Encrypts fact content.

    Returns:
        A zero-argument callable; each call is an async context manager that
        opens a fresh session and yields a `MemoryUnitOfWork`, rolling back on error.
    """

    @asynccontextmanager
    async def scope() -> AsyncIterator[MemoryUnitOfWork]:
        async with get_session_factory()() as session:
            try:
                yield MemoryUnitOfWork(session, MemoryRepository(session, cipher))
            except Exception:
                await session.rollback()
                raise

    return scope
