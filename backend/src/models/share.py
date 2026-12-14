"""Data contracts for what shared characters bring in, and reports about them (S5.4).

Nothing here ever holds text: a report is a reason from a fixed list, so no user writing is stored.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ShareEventKind = Literal["view", "copy", "report"]
ReportReason = Literal["minor", "sexual", "hateful", "harassment", "other"]


class ReportSharedRequest(BaseModel):
    """Body of `POST /api/shared/{token}/report`: a reason only, never free text."""

    model_config = ConfigDict(extra="forbid")

    reason: ReportReason = Field(description="Why. `minor` suspends sharing at once.")


class SuspendedShare(BaseModel):
    """A character whose sharing is suspended, waiting for an operator."""

    persona_id: UUID = Field(description="The persona; look it up to review it.")
    suspended_at: datetime = Field(description="When reports suspended it.")
    reports: dict[str, int] = Field(description="Reports since the last review, by reason.")


class ShareReport(BaseModel):
    """What share links did in a period, from one query (`scripts/share_report.py`)."""

    views: int = Field(ge=0, description="Shared pages opened.")
    copies: int = Field(ge=0, description="Characters made someone's own.")
    copies_by_new_accounts: int = Field(ge=0, description="Copies by accounts under a day old: sign-ups a link brought.")
    reports: dict[str, int] = Field(description="Reports by reason.")
