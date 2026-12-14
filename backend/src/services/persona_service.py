"""Authoring custom personas (S2.5.2).

A custom persona is the user's own character. Nothing here screens its text
(`SPEC.md` §3): the protection is structural and lives in
`personas/base.py::compose_system_prompt` (base instructions always first) and
`persona_config_for` (mode comes from the companion, never from persona text).
What this service does enforce is ownership: starters are read-only, and one
user can never see, edit or delete another's.

**Sharing (S5.2)** is the one exception to "nothing is screened": a shared persona is
shown on a public page with no age gate, so it must not be `intimate` or describe sex.
That is checked when sharing and again on every read, so an edit cannot slip past it.
"""

import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import cast
from uuid import UUID

from src.personas.looks import APPEARANCE, Look
from src.models.companion import (
    CreatePersonaRequest,
    PersonaPublic,
    PersonaRecord,
    SharedPersonaPublic,
    UpdatePersonaRequest,
)
from src.models.share import ReportReason
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.share_event_repository import ShareEventRepository
from src.services.safety.media_policy import is_non_consent, is_sexual

#: Bounds storage and the size of a persona list per user.
MAX_CUSTOM_PERSONAS = 20
#: How many a user may write without a plan that includes persona authoring.
FREE_CUSTOM_PERSONAS = 1
#: Reports (any reason) since the last review that suspend sharing (S5.4). A report of a minor suspends at once.
SHARE_REPORT_THRESHOLD = 3
#: A copy by an account younger than this counts as a sign-up the link brought in.
NEW_ACCOUNT_AGE = timedelta(days=1)


class PersonaNotFoundError(Exception):
    """Raised when a persona does not exist, is a read-only starter, or belongs to someone else (one error for all)."""


class PersonaLimitError(Exception):
    """Raised when a user already has `MAX_CUSTOM_PERSONAS` custom personas."""


class PersonaInUseError(Exception):
    """Raised when deleting a persona a companion is still playing."""


class PersonaNotShareableError(Exception):
    """Raised when sharing a persona that may not be shown publicly; the message says why, without quoting it."""


def unshareable_reason(persona: PersonaRecord) -> str | None:
    """Why a persona may not be shown on a public page, or `None` if it may.

    Args:
        persona: The persona to judge.

    Returns:
        A sentence for its author, or `None` when it can be shared.
    """
    if persona.user_id is None:
        return "Only characters you wrote can be shared."
    if persona.share_suspended_at is not None:
        return "This character was reported and is waiting for review, so it cannot be shared for now."
    if persona.default_mode == "intimate":
        return "Romantic / intimate (18+) characters cannot be shared."
    text = "\n".join((persona.name, persona.backstory, persona.personality, persona.tone, persona.system_text))
    if is_sexual(text) or is_non_consent(text):
        return "Shared characters are public, so they cannot describe sex. Edit the text and try again."
    return None


class PersonaService:
    """Create, list, edit and delete a user's own personas."""

    def __init__(
        self,
        personas: PersonaRepository,
        companions: CompanionRepository,
        commit: Callable[[], Awaitable[None]],
        events: ShareEventRepository,
    ) -> None:
        """Initialize the service.

        Args:
            personas: Persona persistence.
            companions: Used to refuse deleting a persona that is in use.
            commit: Commits the current transaction.
            events: Where views, copies and reports of shared characters are counted (S5.4).
        """
        self._personas = personas
        self._companions = companions
        self._commit = commit
        self._events = events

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

    async def _owned(self, user_id: UUID, persona_id: UUID) -> PersonaRecord:
        persona = await self._personas.get(persona_id)
        if persona is None or persona.user_id != user_id:  # starters have no user_id, so they are never "owned"
            raise PersonaNotFoundError(str(persona_id))
        return persona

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
        if record.share_token is not None and unshareable_reason(record) is not None:
            # An edit that makes it unfit for a public page ends the share, so the owner sees it is no longer shared.
            record = await self._personas.update(persona_id, share_token=None)
        await self._commit()
        return PersonaPublic.model_validate(record, from_attributes=True)

    async def share(self, user_id: UUID, persona_id: UUID) -> PersonaPublic:
        """Share one of the user's own personas under a link; the same link if it is already shared.

        Raises:
            PersonaNotFoundError: Not found, a starter, or someone else's.
            PersonaNotShareableError: It may not be shown publicly (the message says why).
        """
        record = await self._owned(user_id, persona_id)
        reason = unshareable_reason(record)
        if reason is not None:
            raise PersonaNotShareableError(reason)
        if record.share_token is None:
            record = await self._personas.update(persona_id, share_token=secrets.token_urlsafe(16))
            await self._commit()
        return PersonaPublic.model_validate(record, from_attributes=True)

    async def unshare(self, user_id: UUID, persona_id: UUID) -> PersonaPublic:
        """Stop sharing: the link stops working at once, and sharing again makes a new one.

        Raises:
            PersonaNotFoundError: Not found, a starter, or someone else's.
        """
        await self._owned(user_id, persona_id)
        record = await self._personas.update(persona_id, share_token=None)
        await self._commit()
        return PersonaPublic.model_validate(record, from_attributes=True)

    async def _shared(self, token: str) -> PersonaRecord:
        record = await self._personas.get_by_share_token(token)
        # Judged on every read: the word list or the persona may have changed since it was shared.
        if record is None or unshareable_reason(record) is not None:
            raise PersonaNotFoundError("shared persona")
        return record

    async def get_shared(self, token: str) -> SharedPersonaPublic:
        """The shared persona behind a link, as anyone may see it. Counts nothing; see `view_shared`.

        Raises:
            PersonaNotFoundError: No such link, no longer shared, or no longer fit to show (one error for all).
        """
        return SharedPersonaPublic.model_validate(await self._shared(token), from_attributes=True)

    async def view_shared(self, token: str, viewer_id: UUID | None) -> SharedPersonaPublic:
        """`get_shared`, counted as a view of the link (S5.4).

        Raises:
            PersonaNotFoundError: As for `get_shared`.
        """
        record = await self._shared(token)
        await self._events.add("view", record.id, viewer_id)
        await self._commit()
        return SharedPersonaPublic.model_validate(record, from_attributes=True)

    async def copy_shared(self, user_id: UUID, token: str, account_created_at: datetime) -> PersonaPublic:
        """Make a shared persona the user's own: an independent copy that the author's later edits do not change.

        Args:
            user_id: Who is copying.
            token: The link.
            account_created_at: When their account was made; a young one means the link brought a sign-up.

        Raises:
            PersonaNotFoundError: As for `get_shared`.
            PersonaLimitError: The user is at the limit.
        """
        source = await self._shared(token)
        new_account = datetime.now(timezone.utc) - account_created_at < NEW_ACCOUNT_AGE
        await self._events.add("copy", source.id, user_id, new_account=new_account)  # committed by `create`
        look = cast(Look, source.avatar_key if source.avatar_key in APPEARANCE else "")
        return await self.create(
            user_id,
            CreatePersonaRequest(
                name=source.name,
                backstory=source.backstory,
                personality=source.personality,
                tone=source.tone,
                system_text=source.system_text,
                default_mode=source.default_mode,
                avatar_key=look,
            ),
        )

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

    async def report_shared(self, token: str, reason: ReportReason, reporter_id: UUID | None) -> None:
        """Report a shared character; enough reports, or one of a minor, suspend its sharing (S5.4).

        A person who already reported it changes nothing, so one account cannot reach the threshold alone.

        Args:
            token: The link.
            reason: Why, from a fixed list.
            reporter_id: The signed-in reporter, or `None` for a visitor (the route bounds those per IP).

        Raises:
            PersonaNotFoundError: As for `get_shared`.
        """
        record = await self._shared(token)
        if reporter_id is not None and await self._events.has_reported(record.id, reporter_id):
            return
        await self._events.add("report", record.id, reporter_id, reason=reason)
        if reason == "minor" or await self._events.reports_since(record.id, record.share_reviewed_at) >= SHARE_REPORT_THRESHOLD:
            await self._personas.update(record.id, share_token=None, share_suspended_at=datetime.now(timezone.utc))
        await self._commit()

    async def restore_share(self, persona_id: UUID) -> None:
        """Operator only: lift a suspension after review. Reports before now stop counting; the author shares again.

        Raises:
            PersonaNotFoundError: No such persona.
        """
        if await self._personas.get(persona_id) is None:
            raise PersonaNotFoundError(str(persona_id))
        await self._personas.update(persona_id, share_suspended_at=None, share_reviewed_at=datetime.now(timezone.utc))
        await self._commit()
