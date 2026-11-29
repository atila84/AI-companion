"""Data contracts for age verification (S3.1.1).

Only the *outcome* of a check is ever stored: no ID document, selfie, date of
birth or any other personal data (`product/tasks.md` F3.1). The vendor holds
whatever it collected; we keep that a check happened, who ran it and the result.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class VerificationStatus(StrEnum):
    """Result of one check."""

    PENDING = "pending"
    VERIFIED = "verified"
    FAILED = "failed"


class AgeVerificationRecord(BaseModel):
    """An `age_verifications` row. Deliberately has no field that could hold identity data."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    user_id: UUID = Field(description="The user who was checked.")
    vendor: str = Field(description="Which provider ran the check (e.g. `dev_stub`).")
    vendor_ref: str = Field(description="The provider's opaque reference for the check.")
    status: VerificationStatus = Field(description="Outcome so far.")
    created_at: datetime = Field(description="When the check was started.")
    verified_at: datetime | None = Field(default=None, description="When it passed, if it did.")


class VerificationStart(BaseModel):
    """What a provider returns when a check is started."""

    ref: str = Field(min_length=1, description="The provider's reference for this check.")
    redirect_url: str | None = Field(default=None, description="Where to send the user to complete it, if anywhere.")
    status: VerificationStatus = Field(description="`verified` when the provider decided immediately.")


class AgeVerificationStatus(BaseModel):
    """What the client is told about the current user's verification."""

    state: Literal["unavailable", "none", "pending", "verified", "failed"] = Field(
        description="`unavailable`: no provider is configured, so the 18+ tier is off for everyone."
    )
    redirect_url: str | None = Field(default=None, description="Where to complete a pending check.")
