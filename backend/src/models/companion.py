"""Data contracts for personas and companions (S1.3.1).

A *persona* is a character: who they are, in words. A *companion* is a user's
relationship with one: it owns the **mode**, which decides the system prompt,
the model routing and the content tier. Mode lives on the companion and never
on the persona, so persona text, which is user-authored and unscreened, has no
way to select a more permissive tier (SPEC.md §3, §5).
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from src.personas.looks import Look
from pydantic import BaseModel, ConfigDict, Field, model_validator

Mode = Literal["companionship", "roleplay", "intimate"]

NAME_MAX = 80
TEXT_MAX = 4000


class PersonaRecord(BaseModel):
    """A `personas` row. `user_id is None` marks a starter persona shipped with the app."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    user_id: UUID | None = Field(description="Author, or `None` for a starter.")
    slug: str | None = Field(description="Stable key for starters (e.g. `companion`); `None` for custom.")
    name: str = Field(max_length=NAME_MAX, description="Display name.")
    backstory: str = Field(max_length=TEXT_MAX, description="Who they are and where they come from.")
    personality: str = Field(max_length=TEXT_MAX, description="How they think and behave.")
    tone: str = Field(max_length=TEXT_MAX, description="How they speak.")
    system_text: str = Field(max_length=TEXT_MAX, description="Free-form extra instructions from the author.")
    default_mode: Mode = Field(description="The mode a new companion with this persona starts in.")
    tagline: str = Field(default="", description="One line shown on the gallery card.")
    vibe: str = Field(default="", description="Gallery filter: warm, calm, playful or story.")
    greeting: str = Field(default="", description="Opening line. Display only: never sent to a model.")
    avatar_key: str = Field(default="", description="Names a portrait file shipped with the app; never a URL.")
    age: int | None = Field(default=None, ge=21, description="The fictional character's age; always an adult.")
    appearance: str = Field(default="", description="What she looks like, for pictures of her. Not public.")
    share_token: str | None = Field(default=None, description="The link it is shared under (S5.2); `None` = not shared.")
    share_suspended_at: datetime | None = Field(default=None, description="Reports suspended sharing (S5.4) until review.")
    share_reviewed_at: datetime | None = Field(default=None, description="Last operator review; older reports no longer count.")
    created_at: datetime = Field(description="Creation time (UTC).")


class CompanionRecord(BaseModel):
    """A `companions` row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    user_id: UUID = Field(description="Owner.")
    persona_id: UUID = Field(description="The character this companion plays.")
    name: str = Field(max_length=NAME_MAX, description="What the user calls them.")
    mode: Mode = Field(description="Conversation mode; selects prompt, routing and content tier.")
    memory_enabled: bool = Field(default=True, description="Whether the companion learns and uses memory.")
    memory_reset_at: datetime | None = Field(default=None, description="When the user last wiped its memory.")
    created_at: datetime = Field(description="Creation time (UTC).")


class PersonaPublic(BaseModel):
    """A persona as clients see it."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str | None
    name: str
    backstory: str
    personality: str
    tone: str
    system_text: str = ""
    default_mode: Mode
    tagline: str = Field(default="", description="One line shown on the gallery card.")
    vibe: str = Field(default="", description="Gallery filter: warm, calm, playful or story.")
    greeting: str = Field(default="", description="Opening line. Display only: never sent to a model.")
    avatar_key: str = Field(default="", description="Names a portrait file shipped with the app; never a URL.")
    age: int | None = Field(default=None, ge=21, description="The fictional character's age; always an adult.")
    share_token: str | None = Field(
        default=None, description="Set only on the owner's own persona while it is shared (S5.2); `None` otherwise."
    )


class SharedPersonaPublic(BaseModel):
    """A shared character as anyone with the link sees it (S5.2).

    Exactly what a copy would contain, so nothing is hidden from the person copying it. Never the author, the
    persona's id or its `appearance`.
    """

    name: str
    backstory: str
    personality: str
    tone: str
    system_text: str
    default_mode: Mode = Field(description="Never `intimate`: such a persona cannot be shared.")
    avatar_key: str = Field(default="", description="Names a portrait file shipped with the app; never a URL.")


class CompanionPublic(BaseModel):
    """A companion as clients see it, with its persona inlined."""

    id: UUID
    name: str
    mode: Mode
    persona: PersonaPublic
    created_at: datetime


class UpdateCompanionRequest(BaseModel):
    """Body of `PATCH /api/companions/{id}`. Omitted fields are left unchanged."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    persona_id: UUID | None = Field(default=None, description="Switch to another persona.")
    mode: Mode | None = Field(default=None, description="Switch conversation mode.")


class CreateCompanionRequest(BaseModel):
    """Body of `POST /api/companions`: start a relationship with a persona."""

    model_config = ConfigDict(extra="forbid")

    persona_id: UUID = Field(description="A starter, or one of the user's own personas.")
    name: str | None = Field(default=None, max_length=NAME_MAX, description="Defaults to the persona's name.")
    mode: Mode | None = Field(
        default=None,
        description="Defaults to the persona's mode, except that `intimate` is only ever entered when sent explicitly.",
    )

    @model_validator(mode="after")
    def _tidy(self) -> "CreateCompanionRequest":
        if self.name is not None:
            self.name = " ".join(self.name.split())
            if not self.name:
                raise ValueError("name must not be blank")
        return self


class CreatePersonaRequest(BaseModel):
    """Body of `POST /api/personas`: a user-authored character.

    The text is deliberately **not screened** here (`SPEC.md` §3): safety is enforced when the
    prompt is built, where the un-overridable prefix always comes first and the mode comes from
    the companion, never from this text.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=NAME_MAX, description="Display name.")
    backstory: str = Field(default="", max_length=TEXT_MAX, description="Who they are.")
    personality: str = Field(default="", max_length=TEXT_MAX, description="How they behave.")
    tone: str = Field(default="", max_length=TEXT_MAX, description="How they speak.")
    system_text: str = Field(default="", max_length=TEXT_MAX, description="Extra free-form instructions.")
    default_mode: Mode = Field(default="companionship", description="Mode a companion starts in; only a hint.")
    avatar_key: Look = Field(default="", description="One of the preset faces; never an address.")

    @model_validator(mode="after")
    def _tidy(self) -> "CreatePersonaRequest":
        self.name = " ".join(self.name.split())
        if not self.name:
            raise ValueError("name must not be blank")
        for field in ("backstory", "personality", "tone", "system_text"):
            setattr(self, field, getattr(self, field).strip())
        return self


class UpdatePersonaRequest(BaseModel):
    """Body of `PATCH /api/personas/{id}`. Omitted fields are left unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    backstory: str | None = Field(default=None, max_length=TEXT_MAX)
    personality: str | None = Field(default=None, max_length=TEXT_MAX)
    tone: str | None = Field(default=None, max_length=TEXT_MAX)
    system_text: str | None = Field(default=None, max_length=TEXT_MAX)
    default_mode: Mode | None = None
    avatar_key: Look | None = None

    @model_validator(mode="after")
    def _tidy(self) -> "UpdatePersonaRequest":
        if self.name is not None:
            self.name = " ".join(self.name.split())
            if not self.name:
                raise ValueError("name must not be blank")
        for field in ("backstory", "personality", "tone", "system_text"):
            value = getattr(self, field)
            if value is not None:
                setattr(self, field, value.strip())
        if not self.model_dump(exclude_none=True):
            raise ValueError("Send at least one field to change")
        return self
