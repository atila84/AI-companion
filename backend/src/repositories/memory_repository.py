"""Persistence for memory facts. Encrypts `key` and `value`; services see plaintext."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.sql import func
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_session_factory
from datetime import datetime

from src.models.memory import Category, MemoryFactRecord, MemoryResetResult, SourceSession
from src.repositories.encryption import ContentCipher
from src.repositories.orm import ChatSessionRow, CompanionRow, MemoryFactRow, MessageRow, SessionSummaryRow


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
        pinned: bool = False,
    ) -> MemoryFactRecord:
        """Store one fact.

        Args:
            companion_id: The companion that learned it.
            category: Coarse grouping.
            key: Short label; encrypted here.
            value: The fact; encrypted here.
            confidence: Extraction certainty, 0 to 1.
            source_message_id: The message it came from.
            pinned: Carried over from the fact this one replaces.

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
            pinned=pinned,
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

    async def get_current(self, companion_id: UUID, fact_id: UUID) -> MemoryFactRecord | None:
        """Return one live fact of this companion, or `None` (missing, superseded, or someone else's)."""
        result = await self._session.execute(
            select(MemoryFactRow).where(
                MemoryFactRow.id == fact_id,
                MemoryFactRow.companion_id == companion_id,
                MemoryFactRow.superseded_by.is_(None),
            )
        )
        row = result.scalar_one_or_none()
        return self._to_record(row) if row else None

    async def set_value(self, fact_id: UUID, value: str) -> MemoryFactRecord:
        """Replace a fact's value as the user's own edit.

        Marks it `user_edited`, so extraction will never overwrite it.

        Args:
            fact_id: The fact to change.
            value: Plaintext; encrypted here.
        """
        row = await self._session.get(MemoryFactRow, fact_id)
        if row is None:  # pragma: no cover - callers check ownership first
            raise LookupError(f"No fact {fact_id}")
        row.value_ciphertext = self._cipher.encrypt(value)
        row.user_edited = True
        row.updated_at = func.clock_timestamp()
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_record(row)

    async def set_pinned(self, fact_id: UUID, pinned: bool) -> MemoryFactRecord:
        """Pin or unpin a fact. Pinning is not an edit of its content, so `user_edited` is untouched."""
        row = await self._session.get(MemoryFactRow, fact_id)
        if row is None:  # pragma: no cover - callers check ownership first
            raise LookupError(f"No fact {fact_id}")
        row.pinned = pinned
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_record(row)

    async def reset_at(self, companion_id: UUID) -> datetime | None:
        """When this companion's memory was last wiped, or `None` if never."""
        return (
            await self._session.execute(select(CompanionRow.memory_reset_at).where(CompanionRow.id == companion_id))
        ).scalar_one_or_none()

    async def is_enabled(self, companion_id: UUID) -> bool:
        """Whether memory is on for this companion (a missing companion counts as on: callers check ownership)."""
        value = (
            await self._session.execute(select(CompanionRow.memory_enabled).where(CompanionRow.id == companion_id))
        ).scalar_one_or_none()
        return True if value is None else bool(value)

    async def set_enabled(self, companion_id: UUID, enabled: bool) -> None:
        """Pause or resume memory. Stored facts and summaries are kept either way."""
        await self._session.execute(
            update(CompanionRow).where(CompanionRow.id == companion_id).values(memory_enabled=enabled)
        )
        await self._session.flush()

    async def reset_all(self, companion_id: UUID) -> MemoryResetResult:
        """Wipe everything this companion remembers: **delete** the rows, do not flag them.

        Removes every fact (including superseded history) and every session
        summary, and stamps the companion's `memory_reset_at` so background
        work already in flight cannot write old knowledge back. The chat
        messages themselves are not touched: they are the user's conversations,
        not the companion's memory.

        Returns:
            How many facts and summaries were deleted.
        """
        facts = await self._session.execute(delete(MemoryFactRow).where(MemoryFactRow.companion_id == companion_id))
        summaries = await self._session.execute(
            delete(SessionSummaryRow).where(SessionSummaryRow.companion_id == companion_id)
        )
        await self._session.execute(
            update(CompanionRow).where(CompanionRow.id == companion_id).values(memory_reset_at=func.clock_timestamp())
        )
        await self._session.flush()
        return MemoryResetResult(facts_deleted=int(facts.rowcount), summaries_deleted=int(summaries.rowcount))

    async def source_sessions(self, message_ids: list[UUID]) -> dict[UUID, SourceSession]:
        """Map message ids to the chat they were said in (one query, however many facts).

        Args:
            message_ids: `source_message_id` values; unknown ids are simply absent from the result.
        """
        if not message_ids:
            return {}
        result = await self._session.execute(
            select(MessageRow.id, ChatSessionRow.id, ChatSessionRow.title)
            .join(ChatSessionRow, ChatSessionRow.id == MessageRow.session_id)
            .where(MessageRow.id.in_(message_ids))
        )
        return {mid: SourceSession(id=sid, title=title) for mid, sid, title in result.all()}

    async def list_all(self, companion_id: UUID) -> list[MemoryFactRecord]:
        """Every fact of the companion including superseded earlier values, oldest first (for the data export)."""
        result = await self._session.execute(
            select(MemoryFactRow).where(MemoryFactRow.companion_id == companion_id).order_by(MemoryFactRow.created_at, MemoryFactRow.id)
        )
        return [self._to_record(row) for row in result.scalars().all()]

    async def supersede(self, old_id: UUID, by_id: UUID) -> None:
        """Mark a fact as replaced by a newer one, keeping its value as history.

        Args:
            old_id: The fact being replaced.
            by_id: The fact that replaces it.
        """
        await self._session.execute(
            update(MemoryFactRow)
            .where(MemoryFactRow.id == old_id)
            .values(superseded_by=by_id, updated_at=func.clock_timestamp())
        )
        await self._session.flush()

    async def _ancestor_ids(self, fact_id: UUID) -> list[UUID]:
        """Ids of every earlier version of a fact, newest first (breadth-first along `superseded_by`)."""
        found: list[UUID] = []
        frontier = [fact_id]
        while frontier:
            result = await self._session.execute(
                select(MemoryFactRow.id).where(MemoryFactRow.superseded_by.in_(frontier))
            )
            frontier = [row for row in result.scalars().all() if row not in found]
            found.extend(frontier)
        return found

    async def history_of(self, fact_id: UUID) -> list[MemoryFactRecord]:
        """Return the earlier values a fact replaced, most recent first.

        This is what lets the UI say "changed from X on <date>".
        """
        ids = await self._ancestor_ids(fact_id)
        if not ids:
            return []
        result = await self._session.execute(
            select(MemoryFactRow).where(MemoryFactRow.id.in_(ids)).order_by(MemoryFactRow.created_at.desc())
        )
        return [self._to_record(row) for row in result.scalars().all()]

    async def delete_with_history(self, fact_id: UUID) -> int:
        """Forget a fact **and every earlier version of it**.

        The history goes too, not just the row: the foreign key sets
        `superseded_by` to NULL when its target is deleted, which would turn the
        old versions back into live facts and resurrect the very thing the user
        asked to forget.

        Returns:
            How many rows were deleted.
        """
        ids = [fact_id, *await self._ancestor_ids(fact_id)]
        result = await self._session.execute(delete(MemoryFactRow).where(MemoryFactRow.id.in_(ids)))
        await self._session.flush()
        return int(result.rowcount)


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
