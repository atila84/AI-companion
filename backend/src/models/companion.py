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

from pydantic import BaseModel, ConfigDict, Field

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
    default_mode: Mode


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
