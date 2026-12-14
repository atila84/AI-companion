"""Companions and personas (S1.3.1): who the user is talking to."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from src.models.companion import (
    CompanionPublic,
    CompanionRecord,
    CreateCompanionRequest,
    PersonaPublic,
    PersonaRecord,
    UpdateCompanionRequest,
)
from src.personas.base import PersonaConfig, persona_config_for
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.services.age_verification.base import AgeVerificationRequiredError
from src.services.memory_extraction import companion_lock
from src.services.persona_service import unshareable_reason

#: The starter every new user begins with. It is empty on purpose, so it
#: behaves exactly like the hardcoded persona it replaced.
DEFAULT_STARTER_SLUG = "companion"

#: How many companions one user may have at once.
MAX_COMPANIONS = 20


async def _deny(user_id: UUID) -> bool:
    """Default gate: nobody may enter the 18+ tier unless a real gate is wired in."""
    return False


class CompanionNotFoundError(Exception):
    """Raised when a companion does not exist *or belongs to someone else*.

    One error for both, so a caller cannot probe for other users' ids.
    """


class CompanionLimitError(Exception):
    """Raised when a user already has `MAX_COMPANIONS` companions."""


class PersonaNotFoundError(Exception):
    """Raised when a persona does not exist or is not visible to the user."""


class CompanionService:
    """Owns companion lifecycle and turns one into the persona the chat layer uses."""

    def __init__(
        self,
        companions: CompanionRepository,
        personas: PersonaRepository,
        commit: Callable[[], Awaitable[None]],
        intimate_gate: Callable[[UUID], Awaitable[bool]] = _deny,
    ) -> None:
        """Initialize the service.

        Args:
            companions: Companion persistence.
            personas: Persona persistence.
            commit: Commits the current transaction.
            intimate_gate: Whether a user may enter the 18+ tier (`AgeVerificationService.is_verified`).
                **Defaults to denying everyone**, so forgetting to wire it closes the tier.
        """
        self._companions = companions
        self._personas = personas
        self._commit = commit
        self._intimate_gate = intimate_gate

    async def list_starters(self) -> list[PersonaPublic]:
        """Return the personas shipped with the app."""
        return [PersonaPublic.model_validate(p, from_attributes=True) for p in await self._personas.list_starters()]

    async def _ensure_default(self, user_id: UUID) -> list[CompanionRecord]:
        """Return the user's companions, creating the default one on first use.

        A user with none gets one built from the default starter.
        """
        existing = await self._companions.list_for_user(user_id)
        if existing:
            return existing
        starter = await self._personas.get_starter_by_slug(DEFAULT_STARTER_SLUG)
        if starter is None:
            raise RuntimeError(f"Starter persona {DEFAULT_STARTER_SLUG!r} is missing: run `alembic upgrade head`")
        created = await self._companions.add(
            user_id=user_id, persona_id=starter.id, name=starter.name, mode=starter.default_mode
        )
        await self._commit()
        return [created]

    async def primary_companion(self, user_id: UUID) -> CompanionRecord:
        """Return the user's oldest companion, creating the default one on first use."""
        return (await self._ensure_default(user_id))[0]

    async def resolve(self, user_id: UUID, companion_id: UUID | None) -> CompanionRecord:
        """Return the companion a request is about, only if it belongs to the user.

        Args:
            user_id: The signed-in user.
            companion_id: The companion named by the client; `None` means the oldest one.

        Raises:
            CompanionNotFoundError: Not found, or not the user's.
        """
        if companion_id is None:
            return await self.primary_companion(user_id)
        companion = await self._companions.get(companion_id)
        if companion is None or companion.user_id != user_id:
            raise CompanionNotFoundError(str(companion_id))
        return companion

    async def _visible_persona(self, user_id: UUID, persona_id: UUID) -> PersonaRecord:
        persona = await self._personas.get(persona_id)
        if persona is None or persona.user_id not in (None, user_id):
            raise PersonaNotFoundError(str(persona_id))
        return persona

    async def create(self, user_id: UUID, request: CreateCompanionRequest) -> CompanionPublic:
        """Start a companion with its own chats, mode and memory.

        Args:
            user_id: The signed-in user.
            request: The persona to play, and optionally a name and mode.

        Returns:
            The new companion.

        Raises:
            PersonaNotFoundError: The persona does not exist or is someone else's custom persona.
            AgeVerificationRequiredError: Asking for `intimate` mode without a verified age check.
            CompanionLimitError: The user already has `MAX_COMPANIONS`.
        """
        persona = await self._visible_persona(user_id, request.persona_id)
        if request.mode == "intimate" and not await self._intimate_gate(user_id):
            raise AgeVerificationRequiredError(str(user_id))
        if len(await self._companions.list_for_user(user_id)) >= MAX_COMPANIONS:
            raise CompanionLimitError(str(MAX_COMPANIONS))
        # A persona's default never enters the 18+ tier by itself: that needs an explicit mode, as in `update`.
        default = persona.default_mode if persona.default_mode != "intimate" else "companionship"
        companion = await self._companions.add(
            user_id=user_id, persona_id=persona.id, name=request.name or persona.name, mode=request.mode or default
        )
        await self._commit()
        return await self._public(companion)

    async def delete(self, user_id: UUID, companion_id: UUID) -> None:
        """Delete a companion with its chats and memory, for good.

        Runs under the companion's lock, so a background memory write either finishes first (and is
        deleted too) or finds the companion gone.

        Raises:
            CompanionNotFoundError: Not found, or not the user's.
        """
        companion = await self.resolve(user_id, companion_id)
        async with companion_lock(companion.id):
            await self._companions.delete(companion.id)
            await self._commit()

    async def _public(self, companion: CompanionRecord) -> CompanionPublic:
        persona = await self._personas.get(companion.persona_id)
        if persona is None:  # pragma: no cover - the foreign key is RESTRICT
            raise RuntimeError(f"Companion {companion.id} references missing persona {companion.persona_id}")
        return CompanionPublic(
            id=companion.id,
            name=companion.name,
            mode=companion.mode,
            persona=PersonaPublic.model_validate(persona, from_attributes=True),
            created_at=companion.created_at,
        )

    async def list_for_user(self, user_id: UUID, *, create_default: bool = True) -> list[CompanionPublic]:
        """Return a user's companions, oldest first.

        Args:
            user_id: The signed-in user.
            create_default: Give someone with none the default companion.
        """
        found = await (self._ensure_default(user_id) if create_default else self._companions.list_for_user(user_id))
        return [await self._public(c) for c in found]

    async def update(self, user_id: UUID, companion_id: UUID, request: UpdateCompanionRequest) -> CompanionPublic:
        """Rename a companion, switch its persona, or change its mode.

        Args:
            user_id: The signed-in user.
            companion_id: The companion to change.
            request: Fields to change; omitted ones stay as they are.

        Returns:
            The updated companion.

        Raises:
            CompanionNotFoundError: Not found, or not the user's.
            PersonaNotFoundError: The new persona does not exist or is someone else's custom persona.
            AgeVerificationRequiredError: Entering `intimate` mode without a verified age check.
        """
        companion = await self.resolve(user_id, companion_id)

        if request.mode == "intimate" and companion.mode != "intimate" and not await self._intimate_gate(user_id):
            raise AgeVerificationRequiredError(str(companion_id))

        changes = request.model_dump(exclude_none=True)
        if request.persona_id is not None:
            persona = await self._visible_persona(user_id, request.persona_id)
            if request.persona_id != companion.persona_id:
                changes |= await self._follow_persona(companion, persona, request)

        if changes:
            companion = await self._companions.update(companion_id, **changes)
            await self._commit()
        return await self._public(companion)

    async def _follow_persona(
        self, companion: CompanionRecord, persona: PersonaRecord, request: UpdateCompanionRequest
    ) -> dict[str, str]:
        """What else changes when the user picks a different persona, unless they said otherwise.

        - The name follows the persona **only if the user never renamed the companion** (its name still
          equals the old persona's), so a name they chose is never overwritten.
        - The mode follows the persona's default, **except** that picking an `intimate` persona never
          moves the companion into the intimate tier by itself: that needs an explicit `mode` in the
          request, so the client can ask the user to confirm first (age verification, S3.1.1, will hook in there).
        """
        follow: dict[str, str] = {}
        old = await self._personas.get(companion.persona_id)
        if request.name is None and old is not None and companion.name == old.name:
            follow["name"] = persona.name
        if request.mode is None and persona.default_mode != "intimate":
            follow["mode"] = persona.default_mode
        return follow

    async def starter_persona(self, slug: str) -> PersonaConfig:
        """Return the config for trying a starter without an account or a companion, always in `companionship`.

        Args:
            slug: A starter's slug.

        Raises:
            PersonaNotFoundError: No starter has that slug.
        """
        persona = await self._personas.get_starter_by_slug(slug)
        if persona is None:
            raise PersonaNotFoundError(slug)
        return self._trial(persona)

    async def shared_persona(self, token: str) -> PersonaConfig:
        """Return the config for trying a shared character without an account (S5.5), always in `companionship`.

        Judged exactly like its public page, so a link that would show nothing cannot be talked to either.

        Raises:
            PersonaNotFoundError: No such link, no longer shared, or no longer fit to show (one error for all).
        """
        persona = await self._personas.get_by_share_token(token)
        if persona is None or unshareable_reason(persona) is not None:
            raise PersonaNotFoundError("shared persona")
        return self._trial(persona)

    @staticmethod
    def _trial(persona: PersonaRecord) -> PersonaConfig:
        trial = CompanionRecord(
            id=persona.id, user_id=persona.id, persona_id=persona.id, name=persona.name, mode="companionship",
            created_at=persona.created_at,
        )
        return persona_config_for(persona, trial)

    async def chat_persona(self, user_id: UUID, companion_id: UUID | None = None) -> PersonaConfig:
        """Return the persona config chat should use.

        Args:
            user_id: The signed-in user.
            companion_id: The companion the chat belongs to. **Always pass it for a saved chat**: mode and
                persona must come from the same companion as the memory. `None` means the oldest one.

        Raises:
            CompanionNotFoundError: Not found, or not the user's.
        """
        companion = await self.resolve(user_id, companion_id)
        persona: PersonaRecord | None = await self._personas.get(companion.persona_id)
        if persona is None:  # pragma: no cover - the foreign key is RESTRICT
            raise RuntimeError(f"Companion {companion.id} references missing persona")
        return persona_config_for(persona, companion)
