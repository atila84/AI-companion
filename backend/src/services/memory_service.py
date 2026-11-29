"""What the user sees and controls of their companion's memory (F2.3)."""

from collections.abc import Awaitable, Callable
from typing import Protocol
from uuid import UUID

from src.models.memory import MemoryFactPublic, MemoryFactRecord, MemoryResetResult, MemorySettings, SourceSession
from src.models.companion import CompanionRecord
from src.services.memory_extraction import companion_lock


class CompanionLookup(Protocol):
    """Resolves the user's companion (`CompanionService` fits)."""

    async def resolve(self, user_id: UUID, companion_id: UUID | None) -> CompanionRecord:
        """Return the named companion if it is the user's; `None` means their oldest."""
        ...


class FactStore(Protocol):
    """The slice of `MemoryRepository` the memory screen needs."""

    async def list_current(self, companion_id: UUID) -> list[MemoryFactRecord]:
        """Return the companion's live facts."""
        ...

    async def source_sessions(self, message_ids: list[UUID]) -> dict[UUID, SourceSession]:
        """Map message ids to their chat."""
        ...

    async def get_current(self, companion_id: UUID, fact_id: UUID) -> MemoryFactRecord | None:
        """Return one live fact of the companion."""
        ...

    async def set_value(self, fact_id: UUID, value: str) -> MemoryFactRecord:
        """Replace a fact's value as a user edit."""
        ...

    async def set_pinned(self, fact_id: UUID, pinned: bool) -> MemoryFactRecord:
        """Pin or unpin a fact."""
        ...

    async def delete_with_history(self, fact_id: UUID) -> int:
        """Forget a fact and its earlier versions."""
        ...

    async def history_of(self, fact_id: UUID) -> list[MemoryFactRecord]:
        """Return the earlier values the fact replaced."""
        ...

    async def is_enabled(self, companion_id: UUID) -> bool:
        """Whether memory is on."""
        ...

    async def set_enabled(self, companion_id: UUID, enabled: bool) -> None:
        """Pause or resume memory."""
        ...

    async def reset_all(self, companion_id: UUID) -> MemoryResetResult:
        """Delete everything the companion remembers."""
        ...


class SummaryStore(Protocol):
    """The slice of `SessionSummaryRepository` the memory screen needs."""

    async def blank(self, session_ids: list[UUID]) -> int:
        """Erase the text of these sessions' summaries."""
        ...


class MemoryFactNotFoundError(Exception):
    """Raised when a fact does not exist *or belongs to someone else* (one error, so ids cannot be probed)."""


class MemoryService:
    """Lists a user's companion's memory. Every call resolves a companion the signed-in user owns."""

    def __init__(
        self,
        companions: CompanionLookup,
        facts: FactStore,
        commit: Callable[[], Awaitable[None]],
        summaries: SummaryStore,
    ) -> None:
        """Initialize the service.

        Args:
            companions: Finds the user's companion; the only way in, so ids from a client are never trusted.
            facts: Fact persistence.
            commit: Commits the current transaction.
            summaries: Lets forgetting a fact also clear the chat summaries that restate it.
        """
        self._companions = companions
        self._facts = facts
        self._commit = commit
        self._summaries = summaries

    @staticmethod
    def _public(fact: MemoryFactRecord, sources: dict[UUID, SourceSession]) -> MemoryFactPublic:
        return MemoryFactPublic(
            id=fact.id, category=fact.category, key=fact.key, value=fact.value, pinned=fact.pinned,
            user_edited=fact.user_edited,
            source=sources.get(fact.source_message_id) if fact.source_message_id else None,
            updated_at=fact.updated_at,
        )

    async def list_facts(self, user_id: UUID, companion_id: UUID | None = None) -> list[MemoryFactPublic]:
        """Return everything the companion remembers, pinned first and then most recently changed.

        Args:
            user_id: The signed-in user.
            companion_id: Whose memory; `None` means the oldest companion.

        Raises:
            CompanionNotFoundError: The companion is not the user's.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        facts = await self._facts.list_current(companion.id)
        sources = await self._facts.source_sessions([f.source_message_id for f in facts if f.source_message_id])
        ranked = sorted(facts, key=lambda f: (not f.pinned, -f.updated_at.timestamp()))
        return [self._public(f, sources) for f in ranked]

    async def _fact(self, companion: CompanionRecord, fact_id: UUID) -> MemoryFactRecord:
        fact = await self._facts.get_current(companion.id, fact_id)
        if fact is None:
            raise MemoryFactNotFoundError(str(fact_id))
        return fact

    async def update(
        self, user_id: UUID, fact_id: UUID, *, value: str | None = None, pinned: bool | None = None,
        companion_id: UUID | None = None,
    ) -> MemoryFactPublic:
        """Correct a fact's value and/or pin it.

        A corrected value is protected from extraction (`user_edited`); pinning
        alone is not an edit. Runs under the companion's lock so a background
        extraction cannot interleave and overwrite the change.

        Raises:
            MemoryFactNotFoundError: Not found, superseded, or not the user's.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        async with companion_lock(companion.id):
            updated = await self._fact(companion, fact_id)
            if value is not None:
                updated = await self._facts.set_value(fact_id, value)
            if pinned is not None:
                updated = await self._facts.set_pinned(fact_id, pinned)
            await self._commit()
        return self._public(updated, await self._facts.source_sessions(
            [updated.source_message_id] if updated.source_message_id else []))

    async def forget(self, user_id: UUID, fact_id: UUID, companion_id: UUID | None = None) -> None:
        """Delete a fact and every earlier version of it, for good.

        Raises:
            MemoryFactNotFoundError: Not found, superseded, or not the user's.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        async with companion_lock(companion.id):
            fact = await self._fact(companion, fact_id)
            # The summaries of the chats this fact (and the values it replaced) came from may restate
            # it, so forgetting the fact without them would leave it recallable through episodic memory.
            versions = [fact, *await self._facts.history_of(fact_id)]
            sources = await self._facts.source_sessions([v.source_message_id for v in versions if v.source_message_id])
            await self._summaries.blank([s.id for s in sources.values()])
            await self._facts.delete_with_history(fact_id)
            await self._commit()

    async def reset(self, user_id: UUID, companion_id: UUID | None = None) -> MemoryResetResult:
        """Wipe everything the user's companion remembers: facts, their history and session summaries.

        The conversations themselves are kept. Runs under the companion's lock,
        and stamps a reset time so a background extraction or summary that was
        already running cannot write old knowledge back afterwards.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        async with companion_lock(companion.id):
            result = await self._facts.reset_all(companion.id)
            await self._commit()
        return result

    async def get_settings(self, user_id: UUID, companion_id: UUID | None = None) -> MemorySettings:
        """Return whether the user's companion currently learns and uses memory."""
        companion = await self._companions.resolve(user_id, companion_id)
        return MemorySettings(enabled=await self._facts.is_enabled(companion.id))

    async def set_settings(
        self, user_id: UUID, settings: MemorySettings, companion_id: UUID | None = None
    ) -> MemorySettings:
        """Pause or resume memory. Pausing keeps everything stored; it only stops learning and use.

        Under the companion's lock, so an extraction applying at this moment either
        finishes first or sees the pause.
        """
        companion = await self._companions.resolve(user_id, companion_id)
        async with companion_lock(companion.id):
            await self._facts.set_enabled(companion.id, settings.enabled)
            await self._commit()
        return settings
