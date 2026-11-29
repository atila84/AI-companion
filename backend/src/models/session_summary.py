"""Data contract for episodic memory: a rolling summary of a chat session (S2.2.1)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class SessionSummaryRecord(BaseModel):
    """A stored summary, already decrypted by the repository."""

    id: UUID = Field(description="Primary key.")
    session_id: UUID = Field(description="The chat session summarised.")
    companion_id: UUID = Field(description="Owner, so later sessions can recall it (S2.2.2).")
    summary: str = Field(description="Plain-text summary of the messages up to `covers_to`.")
    covers_from: datetime = Field(description="`created_at` of the first message folded in.")
    covers_to: datetime = Field(description="`created_at` of the last message folded in.")
    message_count: int = Field(ge=1, description="How many messages the summary stands for.")
    updated_at: datetime = Field(description="When it was last rewritten.")
