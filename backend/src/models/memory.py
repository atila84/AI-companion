"""Data contracts for semantic memory: facts about the user (S2.1.1).

`ExtractedFact` is the **strict schema the extraction model must satisfy**. Its
output is untrusted text from an LLM that has just read user-controlled input,
so every field is bounded and normalised before anything is stored, and a fact
that fails validation is dropped rather than repaired.
"""

import re
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal["identity", "preference", "relationship", "event", "goal", "other"]
Action = Literal["add", "update", "delete", "noop"]
CATEGORIES: Final[tuple[str, ...]] = ("identity", "preference", "relationship", "event", "goal", "other")

KEY_MAX = 60
VALUE_MAX = 300
MAX_FACTS_PER_EXCHANGE = 10
#: Below this the model is guessing; a wrong "fact" the companion then repeats is worse than a gap.
MIN_CONFIDENCE: Final[float] = 0.5
#: Used when the model gives no usable confidence. Above `MIN_CONFIDENCE` on purpose: a missing number is
#: a formatting slip, not evidence the fact is shaky, and dropping it would throw away a correct fact
#: (a real small model returned `null`, and a copied `0.0-1.0`, for a perfectly good correction).
DEFAULT_CONFIDENCE: Final[float] = 0.6


def _collapse(text: str) -> str:
    """Collapse all whitespace (including newlines) to single spaces.

    Facts are later injected into a system prompt; a value containing a newline
    could otherwise forge a new instruction line there.
    """
    return " ".join(text.split())


class ExtractedFact(BaseModel):
    """One fact the model claims the user stated about themselves."""

    model_config = ConfigDict(extra="forbid")

    category: Category = Field(description="Coarse grouping for the memory UI.")
    key: str = Field(min_length=1, max_length=KEY_MAX, description="Short snake_case label, e.g. `pet_name`.")
    value: str = Field(min_length=1, max_length=VALUE_MAX, description="The fact itself, briefly.")
    confidence: float = Field(
        default=DEFAULT_CONFIDENCE, ge=0.0, le=1.0, description="The model's certainty the user really said this."
    )
    action: Action = Field(
        default="add",
        description="What the user's statement does to the known facts: add a new one, update a "
        "known one they changed, or delete one that is no longer true.",
    )
    target: int | None = Field(
        default=None,
        ge=1,
        description="The number of the known fact an update/delete refers to, as shown to the model. "
        "A position in a list we sent, never a database id.",
    )

    @field_validator("category", mode="before")
    @classmethod
    def _unknown_category_is_other(cls, value: object) -> object:
        """Models invent categories; file those under `other` rather than losing the fact.

        A model that copies the prompt's `identity|preference|...` list back verbatim gets its
        first valid option.
        """
        if isinstance(value, str) and "|" in value:
            value = next((part.strip() for part in value.split("|") if part.strip() in CATEGORIES), value)
        return value if value in CATEGORIES else "other"

    @field_validator("action", mode="before")
    @classmethod
    def _unknown_action_is_add(cls, value: object) -> object:
        """A model that garbles the action still gave us a fact: treat it as a plain add.

        Adding is the safe default: it can only create a duplicate, never lose data.
        """
        normalised = value.strip().lower() if isinstance(value, str) else value
        return normalised if normalised in ("add", "update", "delete", "noop") else "add"

    @field_validator("target", mode="before")
    @classmethod
    def _lenient_target(cls, value: object) -> object:
        """Accept 3, "3" and "[3]"; anything else means "no target" rather than a dropped fact."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value if value >= 1 else None
        if isinstance(value, str):
            match = re.fullmatch(r"\s*\[?\s*(\d+)\s*\]?\s*", value)
            return int(match.group(1)) if match and int(match.group(1)) >= 1 else None
        return None

    @field_validator("key", mode="before")
    @classmethod
    def _normalise_key(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return re.sub(r"[^a-z0-9]+", "_", _collapse(value).lower()).strip("_")[:KEY_MAX]

    @field_validator("value", mode="before")
    @classmethod
    def _normalise_value(cls, value: object) -> object:
        return _collapse(value) if isinstance(value, str) else value

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_confidence(cls, value: object) -> object:
        """Normalise whatever the model put in `confidence`; never discard a fact over it.

        - 85 means 85%, and 1.2 means "very sure": above 1.5 is read as a percentage, and a
          small overshoot clamps to 1.0 (reading 1.2 as 1.2% would silently drop the fact).
        - "0.8" and "85%" are accepted.
        - `null`, a missing value, or junk such as a copied "0.0-1.0" falls back to the default.
        """
        if isinstance(value, str):
            text = value.strip().rstrip("%").strip()
            try:
                value = float(text)
            except ValueError:
                return DEFAULT_CONFIDENCE
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return DEFAULT_CONFIDENCE
        if 1.5 < value <= 100:
            value = value / 100
        return min(max(float(value), 0.0), 1.0)


class MemoryFactRecord(BaseModel):
    """A stored fact, already decrypted by the repository."""

    id: UUID = Field(description="Primary key.")
    companion_id: UUID = Field(description="Facts belong to the companion and span all its sessions.")
    category: Category
    key: str
    value: str
    confidence: float
    source_message_id: UUID | None = Field(description="The message it was learned from; `None` once that is deleted.")
    pinned: bool = Field(description="Always considered when assembling the prompt.")
    user_edited: bool = Field(description="The user changed it; extraction must never overwrite it.")
    superseded_by: UUID | None = Field(description="Newer fact that replaced this one, if any.")
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SourceSession(BaseModel):
    """The chat a fact was learned in, for the memory screen's "where did this come from"."""

    id: UUID = Field(description="The chat session.")
    title: str = Field(description="Its title.")


class MemoryFactPublic(BaseModel):
    """A fact as the memory screen shows it. Deliberately omits internal ids and confidence."""

    id: UUID = Field(description="Fact id, used to edit, pin or delete it.")
    category: Category = Field(description="Group shown in the UI.")
    key: str = Field(description="Short label, e.g. `pet_name`.")
    value: str = Field(description="What the companion remembers.")
    pinned: bool = Field(description="Always considered when building the prompt.")
    user_edited: bool = Field(description="The user changed it; extraction will never overwrite it.")
    source: SourceSession | None = Field(description="The chat it was learned in; `None` if that chat was deleted.")
    updated_at: datetime = Field(description="When it last changed.")


class UpdateFactRequest(BaseModel):
    """Body of `PATCH /api/memory/facts/{id}`: the user correcting or pinning what the companion remembers.

    Send `value` to correct it, `pinned` to pin or unpin it, or both.
    """

    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(default=None, min_length=1, max_length=VALUE_MAX, description="The corrected value.")
    pinned: bool | None = Field(default=None, description="Pin (always considered first) or unpin.")

    @field_validator("value", mode="before")
    @classmethod
    def _tidy(cls, raw: object) -> object:
        """Collapse whitespace so the value cannot forge a new line in a later system prompt."""
        return _collapse(raw) if isinstance(raw, str) else raw

    @model_validator(mode="after")
    def _something_to_change(self) -> "UpdateFactRequest":
        if self.value is None and self.pinned is None:
            raise ValueError("Send `value`, `pinned`, or both")
        return self


class ResetMemoryRequest(BaseModel):
    """Body of `POST /api/memory/reset`. The explicit flag stops an accidental empty POST wiping memory."""

    model_config = ConfigDict(extra="forbid")

    confirm: Literal[True] = Field(description="Must be `true`: this permanently deletes everything remembered.")


class MemoryResetResult(BaseModel):
    """What a reset removed."""

    facts_deleted: int = Field(ge=0, description="Facts deleted, including superseded history.")
    summaries_deleted: int = Field(ge=0, description="Session summaries deleted.")


class MemorySettings(BaseModel):
    """Whether the companion learns and uses memory. Body and response of `/api/memory/settings`."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(description="`False` pauses memory: nothing is extracted, summarised or injected.")
