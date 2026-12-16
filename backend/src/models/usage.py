"""Data contracts for usage metering (S4.2.1, `VISION.md` §5).

Every generation records a `UsageEvent`, so the cost of each user is one query away. The margin
inverts at about 6x median usage, so the earlier this exists the better: limits (S4.2.2) and the
user's own usage view (S4.2.3) are built on it, and nothing in an event holds message text.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

UsageKind = Literal[
    "chat", "image", "video", "memory_extraction", "session_summary", "media_intent", "image_retry"
]

#: One micro-dollar is 1e-6 USD. Integers avoid float drift when summing millions of events.
MICROS_PER_USD = 1_000_000


class UsageEvent(BaseModel):
    """One generation that cost (or could have cost) money."""

    model_config = ConfigDict(frozen=True)

    user_id: UUID | None = Field(default=None, description="Who it is attributed to; `None` for an anonymous visitor.")
    session_id: UUID | None = Field(default=None, description="The saved chat, if any.")
    kind: UsageKind = Field(description="What was generated. Video is metered separately: it is the expensive one.")
    model_id: str | None = Field(default=None, description="Catalog id of the model used, if known.")
    input_tokens: int = Field(default=0, ge=0, description="Estimated tokens sent to the model.")
    output_tokens: int = Field(default=0, ge=0, description="Estimated tokens it produced.")
    units: int = Field(default=0, ge=0, description="Images or videos generated.")
    cost_micros: int = Field(default=0, ge=0, description="Estimated cost in micro-dollars (1e-6 USD).")
    priced: bool = Field(default=True, description="`False` when no price is known for this model, so the cost is a floor.")


class UsageRecord(BaseModel):
    """A stored event."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    session_id: UUID | None
    kind: str
    model_id: str | None
    input_tokens: int
    output_tokens: int
    units: int
    cost_micros: int
    priced: bool
    created_at: datetime


class UserCost(BaseModel):
    """One user's cost for a period, by kind. Produced by a single query."""

    user_id: UUID | None = Field(description="`None` groups anonymous usage.")
    kind: str
    events: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    units: int = Field(ge=0)
    cost_micros: int = Field(ge=0)
    unpriced_events: int = Field(ge=0, description="Events with no known price: the cost above is a floor.")

    @property
    def cost_usd(self) -> float:
        """The cost in dollars."""
        return self.cost_micros / MICROS_PER_USD


class WindowUsage(BaseModel):
    """What one user has used within a rolling window, from a single query."""

    messages: int = Field(ge=0, description="Chat replies.")
    images: int = Field(ge=0)
    videos: int = Field(ge=0)
    cost_micros: int = Field(ge=0)
    oldest_at: datetime | None = Field(default=None, description="When the oldest counted event happened.")


class Allowance(BaseModel):
    """One limited resource, as the user is shown it."""

    used: int = Field(ge=0)
    limit: int | None = Field(description="`None` means unlimited.")


class UsageSnapshot(BaseModel):
    """The user's own usage against their tier's fair-use limits (S4.2.3). Deliberately shows no dollar amounts."""

    tier: str
    window_hours: int
    messages: Allowance
    images: Allowance
    videos: Allowance
    budget_used_percent: int | None = Field(
        description="Share of the daily fair-use budget used (0-100+), or `None` if the tier has no budget."
    )
    resets_in_seconds: int | None = Field(
        description="When the oldest counted usage ages out of the window, so something frees up; `None` if nothing is counted."
    )
