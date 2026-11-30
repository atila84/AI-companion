"""Authoring custom personas (S2.5.2).

A custom persona is the user's own character. Nothing here screens its text
(`SPEC.md` §3): the protection is structural and lives in
`personas/base.py::compose_system_prompt` (base instructions always first) and
`persona_config_for` (mode comes from the companion, never from persona text).
What this service does enforce is ownership: starters are read-only, and one
user can never see, edit or delete another's.
"""

from collections.abc import Awaitable, Callable
from uuid import UUID

from src.personas.looks import APPEARANCE
from src.models.companion import CreatePersonaRequest, PersonaPublic, UpdatePersonaRequest
from src.repositories.companion_repository import CompanionRepository, PersonaRepository

#: Bounds storage and the size of a persona list per user.
MAX_CUSTOM_PERSONAS = 20
#: How many a user may write without a plan that includes persona authoring.
FREE_CUSTOM_PERSONAS = 1


class PersonaNotFoundError(Exception):
    """Raised when a persona does not exist, is a read-only starter, or belongs to someone else (one error for all)."""


class PersonaLimitError(Exception):
    """Raised when a user already has `MAX_CUSTOM_PERSONAS` custom personas."""


class PersonaInUseError(Exception):
    """Raised when deleting a persona a companion is still playing."""


class PersonaService:
    """Create, list, edit and delete a user's own personas."""

    def __init__(
        self, personas: PersonaRepository, companions: CompanionRepository, commit: Callable[[], Awaitable[None]]
    ) -> None:
        """Initialize the service.

        Args:
            personas: Persona persistence.
            companions: Used to refuse deleting a persona that is in use.
            commit: Commits the current transaction.
        """
        self._personas = personas
        self._companions = companions
        self._commit = commit

    async def list_mine(self, user_id: UUID) -> list[PersonaPublic]:
        """Return the user's own personas, oldest first."""
        return [PersonaPublic.model_validate(p, from_attributes=True) for p in await self._personas.list_for_user(user_id)]

    async def create(self, user_id: UUID, request: CreatePersonaRequest) -> PersonaPublic:
        """Save a new custom persona.

        Raises:
            PersonaLimitError: The user is at the limit.
        """
        if len(await self._personas.list_for_user(user_id)) >= MAX_CUSTOM_PERSONAS:
            raise PersonaLimitError(str(MAX_CUSTOM_PERSONAS))
        record = await self._personas.add(user_id=user_id, slug=None, appearance=APPEARANCE.get(request.avatar_key, ""), **request.model_dump())
        await self._commit()
        return PersonaPublic.model_validate(record, from_attributes=True)

    async def _owned(self, user_id: UUID, persona_id: UUID) -> None:
        persona = await self._personas.get(persona_id)
        if persona is None or persona.user_id != user_id:  # starters have no user_id, so they are never "owned"
            raise PersonaNotFoundError(str(persona_id))

    async def update(self, user_id: UUID, persona_id: UUID, request: UpdatePersonaRequest) -> PersonaPublic:
        """Edit one of the user's own personas. A companion playing it changes at once.

        Raises:
            PersonaNotFoundError: Not found, a starter, or someone else's.
        """
        await self._owned(user_id, persona_id)
        changes = request.model_dump(exclude_none=True)
        if request.avatar_key is not None:
            changes["appearance"] = APPEARANCE.get(request.avatar_key, "")  # pictures follow the face
        record = await self._personas.update(persona_id, **changes)
        await self._commit()
        return PersonaPublic.model_validate(record, from_attributes=True)

    async def delete(self, user_id: UUID, persona_id: UUID) -> None:
        """Delete one of the user's own personas.

        Raises:
            PersonaNotFoundError: Not found, a starter, or someone else's.
            PersonaInUseError: A companion is still playing it (switch it first).
        """
        await self._owned(user_id, persona_id)
        if any(c.persona_id == persona_id for c in await self._companions.list_for_user(user_id)):
            raise PersonaInUseError(str(persona_id))
        await self._personas.delete(persona_id)
        await self._commit()
