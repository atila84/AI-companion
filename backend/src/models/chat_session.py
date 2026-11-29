"""Data contracts for named chat sessions (S1.3.2).

A chat session is one conversation thread with a companion, ChatGPT-style: a
user can keep a "main" chat plus separate scenario threads (SPEC.md §4). The
messages inside arrive with S1.3.3.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

TITLE_MAX = 120
DEFAULT_TITLE = "New chat"


def _clean_title(value: str) -> str:
    """Trim a title and reject one that is empty once trimmed."""
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("Title must not be blank")
    return cleaned


class ChatSessionRecord(BaseModel):
    """A `chat_sessions` row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(description="Primary key.")
    companion_id: UUID = Field(description="The companion this thread is with.")
    title: str = Field(max_length=TITLE_MAX, description="User-visible name.")
    last_message_at: datetime = Field(description="Recency, for ordering; moves when a message is saved.")
    created_at: datetime = Field(description="Creation time (UTC).")


class ChatSessionPublic(BaseModel):
    """A chat session as clients see it."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    companion_id: UUID
    title: str
    last_message_at: datetime
    created_at: datetime


class CreateChatSessionRequest(BaseModel):
    """Body of `POST /api/sessions`."""

    title: str = Field(default=DEFAULT_TITLE, max_length=TITLE_MAX, description="Optional name for the thread.")
    companion_id: UUID | None = Field(default=None, description="Who to talk to; omitted means the oldest companion.")

    _clean = field_validator("title")(_clean_title)


class RenameChatSessionRequest(BaseModel):
    """Body of `PATCH /api/sessions/{id}`."""

    title: str = Field(max_length=TITLE_MAX, description="The new name.")

    _clean = field_validator("title")(_clean_title)
