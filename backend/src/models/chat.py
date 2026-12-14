"""Domain and API models for a single chat turn.

These models are shared between the API layer (`api/routes/chat.py`) and the
provider layer (`services/providers/`) — they are a generic `{role, content}`
conversation shape, not tied to any one backend's request/response format, so
using them in both places does not leak provider-specific concerns into the API.
"""

from enum import Enum
from typing import Final
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

# Caps below are deliberately generous application-level backstops, not
# product-tuned limits — there is no auth or rate limiting anywhere in the
# API yet (SPEC.md §4 future work), so an unbounded payload would otherwise
# be forwarded verbatim to a paid LLM provider on every request.
#: What stands in for a media turn's (empty) text in history sent to a model or
#: intent detector. The frontend sends the same strings for anonymous chat
#: (`ChatWindow.tsx`), so the two must agree.
IMAGE_PLACEHOLDER: Final[str] = "[Generated image]"
VIDEO_PLACEHOLDER: Final[str] = "[Generated video]"

_MAX_MESSAGE_LENGTH = 8000
_MAX_MESSAGES_PER_REQUEST = 200


class ChatRole(str, Enum):
    """Who authored a given chat message."""

    USER = "user"
    ASSISTANT = "assistant"


class ChatMessage(BaseModel):
    """A single turn in a conversation.

    Attributes:
        role: Who sent this message.
        content: The message text.
    """

    role: ChatRole
    content: str = Field(min_length=1, max_length=_MAX_MESSAGE_LENGTH)


class ChatRequest(BaseModel):
    """Request body for `POST /api/chat/stream`.

    There is no server-side session state in this increment (see SPEC.md §4 for
    the future persisted-session design) — the client resends the full
    conversation history on every turn, ending with the newest user message.

    Attributes:
        messages: Full conversation so far, oldest first.
        model_id: `ModelCatalogEntry.id` of the model to reply with. `None`
            defers to `services/provider_router.py::ProviderResolver`'s
            persona-mode routing, then `Settings.default_model_id`.
        image_model_id: `ImageCatalogEntry.id` to render with if this turn is
            detected as an image request (see `services/image_intent.py`).
            `None` defers to `Settings.default_image_model_id`.
        video_model_id: `VideoCatalogEntry.id` to render with if this turn is
            detected as a video request (see `services/video_intent.py`).
            `None` defers to `Settings.default_video_model_id`.
        session_id: A saved chat session. When set, the request must be
            signed in and `messages` holds only the **new** user message: the
            server loads the earlier history, and saves both sides of the turn.
            `None` is the stateless mode, where the client sends everything.
        persona_slug: A starter to talk to in a stateless chat (a visitor trying a character). Only a slug, never
            persona text, and always played in `companionship`. Ignored for a saved chat.
        share_token: A shared character to try in a stateless chat (S5.5): the link's token, never text, judged like
            the public page and always played in `companionship`. Not together with `persona_slug`.
    """

    messages: list[ChatMessage] = Field(min_length=1, max_length=_MAX_MESSAGES_PER_REQUEST)
    model_id: str | None = None
    image_model_id: str | None = None
    video_model_id: str | None = None
    session_id: UUID | None = None
    persona_slug: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9-]+$")
    share_token: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")

    @model_validator(mode="after")
    def _one_character(self) -> "ChatRequest":
        if self.persona_slug is not None and self.share_token is not None:
            raise ValueError("Send persona_slug or share_token, not both")
        return self


class StreamChunkType(str, Enum):
    """The kind of payload carried by one SSE `StreamChunk`."""

    TOKEN = "token"
    IMAGE = "image"
    VIDEO = "video"
    DONE = "done"
    ERROR = "error"
    #: Crisis resources shown to a user whose message suggested suicidal thoughts or self-harm (SB 243).
    CRISIS = "crisis"


class StreamChunk(BaseModel):
    """One SSE `data:` payload streamed back to the client.

    Attributes:
        type: Whether this chunk carries a text fragment, a generated image,
            a generated video, marks the end of the stream, or reports an
            error.
        content: Token text for TOKEN chunks, an image URL or
            `data:image/...;base64,...` URI for IMAGE chunks, a video URL or
            `data:video/...;base64,...` URI for VIDEO chunks, an error
            message for ERROR chunks, and `None` for DONE chunks.
    """

    type: StreamChunkType
    content: str | None = None


class ModelDefaults(BaseModel):
    """What a request that names no model runs on, for this person (S8.3), so the picker can say it."""

    model_id: str = Field(description="Text model of a new chat (an intimate companion uses its own model).")
    image_model_id: str = Field(description="Image model when none is chosen.")
    video_model_id: str = Field(description="Video model when none is chosen.")
    adult: bool = Field(description="Whether this person may use 18+ (uncensored) models now.")
