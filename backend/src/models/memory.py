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

from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal["identity", "preference", "relationship", "event", "goal", "other"]
CATEGORIES: Final[tuple[str, ...]] = ("identity", "preference", "relationship", "event", "goal", "other")

KEY_MAX = 60
VALUE_MAX = 300
MAX_FACTS_PER_EXCHANGE = 10
#: Below this the model is guessing; a wrong "fact" the companion then repeats is worse than a gap.
MIN_CONFIDENCE: Final[float] = 0.5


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
    confidence: float = Field(ge=0.0, le=1.0, description="The model's certainty the user really said this.")

    @field_validator("category", mode="before")
    @classmethod
    def _unknown_category_is_other(cls, value: object) -> object:
        """Models invent categories; file those under `other` rather than losing the fact."""
        return value if value in CATEGORIES else "other"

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
        """Models emit 85 meaning 85%, or 1.2 meaning "very sure"; normalise instead of discarding.

        Above 1.5 is read as a percentage. Between 1 and 1.5 is an overshoot of
        a 0-1 scale, so it clamps to 1.0 (reading 1.2 as 1.2% would silently
        drop a fact the model was certain of).
        """
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return value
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
