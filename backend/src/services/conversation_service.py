"""Saved conversations (S1.3.3): history from the database, both sides saved.

For a signed-in user chatting inside a session, the client sends only the new
message. This service loads the earlier history, saves the user's message
*before* generating (so a refresh mid-reply loses nothing the user typed), runs
`ChatService`, and saves the assistant's reply *before* the final `DONE` chunk
(so a reload the instant a reply finishes already shows it).
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

from pydantic import BaseModel

from src.models.chat import (
    IMAGE_PLACEHOLDER,
    VIDEO_PLACEHOLDER,
    ChatMessage,
    ChatRequest,
    ChatRole,
    StreamChunk,
    StreamChunkType,
)
from src.models.message import MediaType, MessagePublic, MessageRecord
from src.personas.base import PersonaConfig
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.message_repository import MessageRepository
from src.services.chat_service import ChatService
from src.services.chat_session_service import ChatSessionNotFoundError

#: Mirrors `ChatMessage.content`'s cap, which history loaded for a model must satisfy.
_MAX_CONTENT = 8000


class InvalidTurnError(Exception):
    """Raised when a session request does not carry exactly one new user message."""


class PreparedTurn(BaseModel):
    """A validated turn: the user's message is saved, and `request` carries full history."""

    session_id: UUID
    request: ChatRequest


def _for_model(message: MessageRecord) -> ChatMessage | None:
    """Convert a stored message to what a model or intent detector should see.

    Media turns have no text, so they appear as the same placeholders the
    frontend uses, which is also what `detect_image_followup` looks for.
    """
    content = message.content
    if message.media_type == "image":
        content = content or IMAGE_PLACEHOLDER
    elif message.media_type == "video":
        content = content or VIDEO_PLACEHOLDER
    if not content.strip():
        return None
    # Keep the tail if a very long reply exceeds the cap: the end is the most recent context.
    return ChatMessage(role=ChatRole(message.role), content=content[-_MAX_CONTENT:])


class ConversationService:
    """Loads and saves a conversation around `ChatService`."""

    def __init__(
        self,
        sessions: ChatSessionRepository,
        messages: MessageRepository,
        chat: ChatService,
        commit: Callable[[], Awaitable[None]],
        history_limit: int,
    ) -> None:
        """Initialize the service.

        Args:
            sessions: Chat session persistence (for ownership checks).
            messages: Message persistence (encrypting).
            chat: Generates the reply.
            commit: Commits the current transaction.
            history_limit: How many recent messages the model sees.
        """
        self._sessions = sessions
        self._messages = messages
        self._chat = chat
        self._commit = commit
        self._history_limit = history_limit

    async def list_messages(self, user_id: UUID, session_id: UUID, *, limit: int = 100) -> list[MessagePublic]:
        """Return a session's newest `limit` messages, oldest first.

        Raises:
            ChatSessionNotFoundError: Not found, or not the user's.
        """
        await self._require_owned(user_id, session_id)
        records = await self._messages.list_recent(session_id, limit=limit)
        return [MessagePublic.model_validate(r, from_attributes=True) for r in records]

    async def _require_owned(self, user_id: UUID, session_id: UUID) -> None:
        if await self._sessions.get_for_user(session_id, user_id) is None:
            raise ChatSessionNotFoundError(str(session_id))

    async def prepare_turn(self, user_id: UUID, request: ChatRequest) -> PreparedTurn:
        """Validate a session turn, save the user's message, and assemble full history.

        Done before streaming starts so a bad request is a proper HTTP error,
        not a stream that opens and then fails.

        Args:
            user_id: The signed-in user.
            request: Must have `session_id` and exactly one user message.

        Returns:
            The turn, ready for `stream_turn`.

        Raises:
            InvalidTurnError: Not exactly one new user message.
            ChatSessionNotFoundError: Session missing or not the user's.
        """
        session_id = request.session_id
        if session_id is None:
            raise InvalidTurnError("session_id is required")
        if len(request.messages) != 1 or request.messages[0].role != ChatRole.USER:
            raise InvalidTurnError("A saved session takes exactly one new user message; the server keeps the history")
        await self._require_owned(user_id, session_id)

        history = [
            m for m in map(_for_model, await self._messages.list_recent(session_id, limit=self._history_limit)) if m
        ]
        new_message = request.messages[0]
        await self._messages.add(session_id=session_id, role="user", content=new_message.content)
        await self._commit()

        return PreparedTurn(
            session_id=session_id,
            request=request.model_copy(update={"messages": [*history, new_message], "session_id": None}),
        )

    async def stream_turn(self, turn: PreparedTurn, persona: PersonaConfig | None) -> AsyncIterator[StreamChunk]:
        """Generate the reply, saving it before the stream's closing chunk.

        A reply that produced nothing (a provider error before any token, a
        safety block) is not saved: there is nothing to show on reload, and an
        empty row would fail the non-empty history check later.

        Args:
            turn: From `prepare_turn`.
            persona: Who is replying.

        Yields:
            The chunks `ChatService` produces, unchanged.
        """
        text: list[str] = []
        media: tuple[str, MediaType] | None = None

        async for chunk in self._chat.stream_chunks(turn.request, persona):
            if chunk.type == StreamChunkType.TOKEN and chunk.content:
                text.append(chunk.content)
            elif chunk.type == StreamChunkType.IMAGE and chunk.content:
                media = (chunk.content, "image")
            elif chunk.type == StreamChunkType.VIDEO and chunk.content:
                media = (chunk.content, "video")
            elif chunk.type in (StreamChunkType.DONE, StreamChunkType.ERROR) and (text or media):
                await self._messages.add(
                    session_id=turn.session_id,
                    role="assistant",
                    content="".join(text),
                    media_url=media[0] if media else None,
                    media_type=media[1] if media else None,
                )
                await self._commit()
                text, media = [], None  # saved: do not save twice
            yield chunk
