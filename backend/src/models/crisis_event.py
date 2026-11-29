"""Data contracts for crisis-intervention records (S3.2.2, California SB 243).

SB 243 requires annual reporting to the Office of Suicide Prevention from 1 July 2027, so the
*fact* of each intervention must be kept. The words that triggered it must not be: an event
holds a time, a level, a category and rule ids, and no user text.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["user_message", "model_reply"]


class CrisisContext(BaseModel):
    """Who and where an intervention happened, passed down to wherever it is recorded."""

    user_id: UUID | None = Field(default=None, description="The signed-in user; `None` for an anonymous visitor.")
    session_id: UUID | None = Field(default=None, description="The saved chat, if the conversation is saved.")


class CrisisEvent(BaseModel):
    """One intervention. Carries no message text, by design."""

    model_config = ConfigDict(frozen=True)

    context: CrisisContext = Field(default_factory=CrisisContext)
    source: Source = Field(description="`user_message`: the user's message was flagged; `model_reply`: the reply was cut.")
    level: Literal["passive", "active", "imminent"] | None = Field(
        default=None, description="Severity (C-SSRS-adapted); `None` for a model reply, which is not graded."
    )
    category: Literal["suicide", "self_harm"] | None = Field(default=None, description="Kind of disclosure, if graded.")
    signals: tuple[str, ...] = Field(default=(), description="Ids of the rules that matched, never the matched text.")


class CrisisEventRecord(BaseModel):
    """A stored event."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    session_id: UUID | None
    source: Source
    level: str | None
    category: str | None
    signals: list[str]
    occurred_at: datetime


class CrisisReport(BaseModel):
    """Counts for an annual report (`scripts/crisis_report.py`)."""

    start: datetime
    end: datetime
    total: int = Field(ge=0, description="Interventions (crisis referrals shown) in the period.")
    by_level: dict[str, int] = Field(description="Counts per level; model replies are under `model_reply`.")
    by_category: dict[str, int]
    distinct_users: int = Field(ge=0, description="Signed-in users involved; anonymous interventions are not counted here.")
