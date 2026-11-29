"""What the user sees and controls of their companion's memory (F2.3)."""

from typing import Protocol
from uuid import UUID

from src.models.memory import MemoryFactPublic, MemoryFactRecord, SourceSession
from src.models.companion import CompanionRecord


class CompanionLookup(Protocol):
    """Resolves the user's companion (`CompanionService` fits)."""

    async def primary_companion(self, user_id: UUID) -> CompanionRecord:
        """Return the user's main companion."""
        ...


class FactStore(Protocol):
    """The slice of `MemoryRepository` the memory screen needs."""

    async def list_current(self, companion_id: UUID) -> list[MemoryFactRecord]:
        """Return the companion's live facts."""
        ...

    async def source_sessions(self, message_ids: list[UUID]) -> dict[UUID, SourceSession]:
        """Map message ids to their chat."""
        ...


class MemoryService:
    """Lists a user's companion's memory. Every call is scoped to the signed-in user's own companion."""

    def __init__(self, companions: CompanionLookup, facts: FactStore) -> None:
        """Initialize the service.

        Args:
            companions: Finds the user's companion; the only way in, so ids from a client are never trusted.
            facts: Fact persistence.
        """
        self._companions = companions
        self._facts = facts

    async def list_facts(self, user_id: UUID) -> list[MemoryFactPublic]:
        """Return everything the companion remembers, pinned first and then most recently changed.

        Args:
            user_id: The signed-in user.
        """
        companion = await self._companions.primary_companion(user_id)
        facts = await self._facts.list_current(companion.id)
        sources = await self._facts.source_sessions([f.source_message_id for f in facts if f.source_message_id])
        ranked = sorted(facts, key=lambda f: (not f.pinned, -f.updated_at.timestamp()))
        return [
            MemoryFactPublic(
                id=f.id, category=f.category, key=f.key, value=f.value, pinned=f.pinned,
                user_edited=f.user_edited, source=sources.get(f.source_message_id) if f.source_message_id else None,
                updated_at=f.updated_at,
            )
            for f in ranked
        ]
