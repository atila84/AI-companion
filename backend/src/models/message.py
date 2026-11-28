"""Data contracts for stored chat messages (S1.3.3)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MediaType = Literal["image", "video"]
Role = Literal["user", "assistant"]


class MessageRecord(BaseModel):
    """A stored message with its content already decrypted by the repository."""

    id: UUID = Field(description="Primary key.")
    session_id: UUID = Field(description="The chat session it belongs to.")
    role: Role = Field(description="Who wrote it.")
    content: str = Field(description="Text. Empty for a media-only reply.")
    media_url: str | None = Field(description="Generated image/video URL or data URI.")
    media_type: MediaType | None = Field(description="Kind of `media_url`.")
    token_count: int | None = Field(description="Approximate size, once usage tracking records it.")
    created_at: datetime = Field(description="When it was saved.")


class MessagePublic(BaseModel):
    """A message as clients see it when reloading a conversation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: Role
    content: str
    media_url: str | None
    media_type: MediaType | None
    created_at: datetime
