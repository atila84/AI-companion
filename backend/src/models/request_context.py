"""Who and where a request happened, passed down to whatever needs to attribute something to it."""

from uuid import UUID

from pydantic import BaseModel, Field


class RequestContext(BaseModel):
    """The user and chat a generation belongs to. Used to attribute crisis events and usage (no message text)."""

    user_id: UUID | None = Field(default=None, description="The signed-in user; `None` for an anonymous visitor.")
    session_id: UUID | None = Field(default=None, description="The saved chat, if the conversation is saved.")
