"""Saved conversations (S1.3.3): history from the database, both sides saved.

For a signed-in user chatting inside a session, the client sends only the new
message. This service loads the earlier history, saves the user's message
*before* generating (so a refresh mid-reply loses nothing the user typed), runs
`ChatService`, and saves the assistant's reply *before* the final `DONE` chunk
(so a reload the instant a reply finishes already shows it).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel

from src.services.chat_service import MediaGate
from src.services.fake_media_filter import remove_fake_media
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
from src.models.chat_session import ChatSessionRecord
from src.services.chat_session_service import ChatSessionNotFoundError
from src.models.request_context import RequestContext
from src.models.memory import MemoryFactRecord
from src.utils.tokens import tokens_for_chars
from src.services.memory_assembly import assemble_memory_block, assemble_recall_block
from src.models.session_summary import SessionSummaryRecord
from src.services.memory_extraction import MemoryExtractor
from src.services.session_summary import SessionSummarizer
from src.utils.background import spawn_background

logger = logging.getLogger(__name__)

#: Summaries fetched per turn; the token budget decides how many actually fit.
RECALL_MAX_SESSIONS = 5


class FactReader(Protocol):
    """What this service needs to read a companion's facts (`MemoryRepository` fits)."""

    async def list_current(self, companion_id: UUID) -> list[MemoryFactRecord]:
        """Return the companion's live facts."""
        ...

    async def is_enabled(self, companion_id: UUID) -> bool:
        """Whether the user has memory switched on for this companion."""
        ...


class SummaryReader(Protocol):
    """What this service needs to read a session's summary (`SessionSummaryRepository` fits)."""

    async def get(self, session_id: UUID) -> SessionSummaryRecord | None:
        """Return the session's summary, if it has one."""
        ...

    async def list_recent_for_companion(
        self, companion_id: UUID, *, exclude: UUID | None, limit: int
    ) -> list[SessionSummaryRecord]:
        """Return the companion's other sessions' summaries, newest first."""
        ...


#: Mirrors `ChatMessage.content`'s cap, which history loaded for a model must satisfy.
_MAX_CONTENT = 8000


class InvalidTurnError(Exception):
    """Raised when a session request does not carry exactly one new user message."""


class PreparedTurn(BaseModel):
    """A validated turn: the user's message is saved, and `request` carries full history."""

    session_id: UUID
    companion_id: UUID
    user_message_id: UUID
    request: ChatRequest
    memory_block: str | None = None
    session_summary: str | None = None
    earlier_sessions: str | None = None
    first_turn: bool = False
    memory_enabled: bool = True


def _shown(message: MessagePublic) -> MessagePublic:
    """A stored message as the user sees it: a reply saved before S8.1 loses its fake pictures."""
    if message.role != "assistant" or message.media_type is not None:
        return message
    return message.model_copy(update={"content": remove_fake_media(message.content)})


def _for_model(message: MessageRecord) -> ChatMessage | None:
    """Convert a stored message to what a model or intent detector should see.

    Media turns have no text, so they appear as the same placeholders the
    frontend uses, which is also what `detect_image_followup` looks for.
    """
    content = message.content
    if message.role == "assistant" and message.media_type is None:
        content = remove_fake_media(content)  # replies saved before S8.1 would teach the model to fake pictures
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
        memory: MemoryExtractor | None = None,
        spawn: Callable[..., Any] = lambda coro, name: spawn_background(coro, name=name),
        facts: FactReader | None = None,
        memory_budget_tokens: int = 0,
        summaries: SummaryReader | None = None,
        summarizer: SessionSummarizer | None = None,
        recall_budget_tokens: int = 0,
    ) -> None:
        """Initialize the service.

        Args:
            sessions: Chat session persistence (for ownership checks).
            messages: Message persistence (encrypting).
            chat: Generates the reply.
            commit: Commits the current transaction.
            history_limit: How many recent messages the model sees.
            memory: Learns facts from finished exchanges; `None` disables it.
            spawn: Starts a coroutine detached from the request. Injectable so
                tests can run (or withhold) the background work deterministically.
            facts: Reads remembered facts for the prompt; `None` disables it.
            memory_budget_tokens: Cap on the facts block; `0` disables it.
            summaries: Reads a session's rolling summary; `None` disables summaries.
            summarizer: Keeps summaries up to date in the background.
            recall_budget_tokens: Cap on the earlier-sessions block; `0` disables recall.
        """
        self._sessions = sessions
        self._messages = messages
        self._chat = chat
        self._commit = commit
        self._history_limit = history_limit
        self._memory = memory
        self._facts = facts
        self._memory_budget = memory_budget_tokens
        self._summaries = summaries
        self._summarizer = summarizer
        self._recall_budget = recall_budget_tokens
        self._spawn: Callable[[Coroutine[Any, Any, Any], str], Any] = spawn

    async def list_messages(self, user_id: UUID, session_id: UUID, *, limit: int = 100) -> list[MessagePublic]:
        """Return a session's newest `limit` messages, oldest first.

        Raises:
            ChatSessionNotFoundError: Not found, or not the user's.
        """
        await self._require_owned(user_id, session_id)
        records = await self._messages.list_recent(session_id, limit=limit)
        return [_shown(MessagePublic.model_validate(r, from_attributes=True)) for r in records]

    async def _require_owned(self, user_id: UUID, session_id: UUID) -> ChatSessionRecord:
        session = await self._sessions.get_for_user(session_id, user_id)
        if session is None:
            raise ChatSessionNotFoundError(str(session_id))
        return session

    async def prepare_turn(
        self, user_id: UUID, request: ChatRequest, memory_window_days: int | None = None
    ) -> PreparedTurn:
        """Validate a session turn, save the user's message, and assemble full history.

        Done before streaming starts so a bad request is a proper HTTP error,
        not a stream that opens and then fails.

        Args:
            user_id: The signed-in user.
            request: Must have `session_id` and exactly one user message.
            memory_window_days: The tier's memory window: facts and earlier chats not touched within it are not
                recalled this turn (they are kept, and return if the user upgrades). `None` = all.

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
        session = await self._require_owned(user_id, session_id)

        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=memory_window_days) if memory_window_days is not None else None
        )
        enabled = await self._memory_on(session.companion_id)
        memory_block = await self._remembered(session.companion_id, cutoff) if enabled else None
        summary = await self._summary_of(session_id) if enabled else None
        earlier = await self._earlier_sessions(session.companion_id, session_id, cutoff) if enabled else None
        # With a summary, only what came after it is sent verbatim: the two never overlap or leave a gap.
        recent = await self._messages.list_recent(
            session_id, limit=self._history_limit, after=summary.covers_to if summary else None
        )
        history = [m for m in map(_for_model, recent) if m]
        first_turn = summary is None and not recent
        new_message = request.messages[0]
        saved = await self._messages.add(
            session_id=session_id,
            role="user",
            content=new_message.content,
            token_count=tokens_for_chars(len(new_message.content)) or None,
        )
        await self._commit()

        return PreparedTurn(
            session_id=session_id,
            companion_id=session.companion_id,
            user_message_id=saved.id,
            request=request.model_copy(update={"messages": [*history, new_message], "session_id": None}),
            memory_block=memory_block,
            session_summary=(summary.summary or None) if summary else None,
            earlier_sessions=earlier,
            first_turn=first_turn and enabled,
            memory_enabled=enabled,
        )

    async def _memory_on(self, companion_id: UUID) -> bool:
        """Whether the user has memory on. If that cannot be read, treat it as off: privacy fails closed."""
        if self._facts is None:
            return True
        try:
            return await self._facts.is_enabled(companion_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Memory switch read failed: %s", type(exc).__name__)
            return False

    async def _earlier_sessions(self, companion_id: UUID, current: UUID, cutoff: datetime | None = None) -> str | None:
        """Build the block recalling the companion's other sessions; a failure means "recall nothing"."""
        if self._summaries is None or self._recall_budget <= 0:
            return None
        try:
            found = await self._summaries.list_recent_for_companion(companion_id, exclude=current, limit=RECALL_MAX_SESSIONS)
            if cutoff is not None:
                found = [s for s in found if s.covers_to >= cutoff]
            return assemble_recall_block(found, self._recall_budget)
        except Exception as exc:  # noqa: BLE001 - degrade to no recall, never fail the turn
            logger.warning("Earlier-session recall failed: %s", type(exc).__name__)
            return None

    async def _summary_of(self, session_id: UUID) -> SessionSummaryRecord | None:
        """Read the session's summary; a failure means "no summary", never a failed turn."""
        if self._summaries is None:
            return None
        try:
            return await self._summaries.get(session_id)
        except Exception as exc:  # noqa: BLE001 - degrade to the plain sliding window
            logger.warning("Session summary read failed: %s", type(exc).__name__)
            return None

    async def _remembered(self, companion_id: UUID, cutoff: datetime | None = None) -> str | None:
        """Build the prompt block of remembered facts; any failure means "remember nothing".

        A broken memory (an unreadable row, a rotated-away key) must not take
        chat down with it. Only the exception type is logged: messages can
        contain what the user told the companion.
        """
        if self._facts is None or self._memory_budget <= 0:
            return None
        try:
            facts = await self._facts.list_current(companion_id)
            if cutoff is not None:  # the tier's window: pinned facts were chosen by the user, so they always stay
                facts = [f for f in facts if f.pinned or f.updated_at >= cutoff]
            return assemble_memory_block(facts, self._memory_budget)
        except Exception as exc:  # noqa: BLE001 - degrade to no memory, never fail the turn
            logger.warning("Memory assembly failed: %s", type(exc).__name__)
            return None

    def _learn_from(
        self, turn: PreparedTurn, reply_text: str, persona: PersonaConfig | None, user_id: UUID | None = None
    ) -> None:
        """Start fact extraction for this exchange without waiting for it.

        Detached on purpose: the stream must finish (and the client see `DONE`)
        whether extraction takes a second, a minute or fails outright.
        """
        if self._memory is None or not turn.memory_enabled:
            return
        user_text = turn.request.messages[-1].content
        if not self._memory.worth_extracting(user_text, reply_text):
            return
        self._spawn(
            self._memory.remember_exchange(
                companion_id=turn.companion_id,
                source_message_id=turn.user_message_id,
                user_text=user_text,
                assistant_text=reply_text,
                chat_model_id=turn.request.model_id,
                persona=persona or PersonaConfig(),
                user_id=user_id,
            ),
            "memory-extraction",
        )

    def _sweep_idle(
        self, companion_id: UUID, current: UUID, persona: PersonaConfig | None, user_id: UUID | None = None,
        model_id: str | None = None,
    ) -> None:
        """A new session has started: close earlier ones that were left without a close."""
        if self._summarizer is None:
            return
        self._spawn(
            self._summarizer.close_idle_sessions(
                companion_id=companion_id, exclude_session_id=current, persona=persona or PersonaConfig(),
                user_id=user_id, chat_model_id=model_id,
            ),
            "session-close-sweep",
        )

    async def close_session(
        self, user_id: UUID, session_id: UUID, persona: PersonaConfig | None, model_id: str | None = None
    ) -> None:
        """The user is leaving a session: summarise it in the background so later sessions can recall it.

        Args:
            user_id: The signed-in user.
            session_id: The session being left.
            persona: The companion's persona, so routing matches the chat.
            model_id: The model to summarise with; `None` uses the persona's usual routing.

        Raises:
            ChatSessionNotFoundError: Not found, or not the user's.
        """
        session = await self._require_owned(user_id, session_id)
        if self._summarizer is None:
            return
        self._spawn(
            self._summarizer.close_session(
                session_id=session_id, companion_id=session.companion_id, chat_model_id=model_id,
                persona=persona or PersonaConfig(), user_id=user_id,
            ),
            "session-close",
        )

    def _summarize(self, turn: PreparedTurn, persona: PersonaConfig | None, user_id: UUID | None = None) -> None:
        """Start a summary update if one may be due, without waiting for it."""
        if self._summarizer is None or not turn.memory_enabled:
            return
        self._spawn(
            self._summarizer.summarize_if_due(
                session_id=turn.session_id,
                companion_id=turn.companion_id,
                chat_model_id=turn.request.model_id,
                persona=persona or PersonaConfig(),
                user_id=user_id,
            ),
            "session-summary",
        )

    async def _save_partial(self, session_id: UUID, content: str, media: tuple[str, MediaType] | None) -> None:
        """Save a reply that was cut off. Never raises: this runs while a dropped connection is being torn down."""
        try:
            await self._messages.add(
                session_id=session_id, role="assistant", content=content,
                token_count=tokens_for_chars(len(content)) or None,
                media_url=media[0] if media else None, media_type=media[1] if media else None,
            )
            await self._commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning("partial reply not saved: %s", type(exc).__name__)

    async def stream_turn(
        self,
        turn: PreparedTurn,
        persona: PersonaConfig | None,
        *,
        intimate_allowed: bool = False,
        user_id: UUID | None = None,
        media_gate: MediaGate | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Generate the reply, saving it before the stream's closing chunk.

        A reply that produced nothing (a provider error before any token, a
        safety block) is not saved: there is nothing to show on reload, and an
        empty row would fail the non-empty history check later.

        Args:
            turn: From `prepare_turn`.
            persona: Who is replying.
            intimate_allowed: Whether the user is a verified adult; passed to the chat engine, default closed.
            user_id: The signed-in user, recorded (with the session) if a crisis intervention happens.

        Yields:
            The chunks `ChatService` produces, unchanged.
        """
        text: list[str] = []
        media: tuple[str, MediaType] | None = None
        crisis_turn = False
        if turn.first_turn:
            self._sweep_idle(turn.companion_id, turn.session_id, persona, user_id, turn.request.model_id)
        if turn.memory_block or turn.session_summary or turn.earlier_sessions:
            persona = (persona or PersonaConfig()).model_copy(
                update={
                    "memory_block": turn.memory_block,
                    "session_summary": turn.session_summary,
                    "earlier_sessions": turn.earlier_sessions,
                }
            )

        context = RequestContext(user_id=user_id, session_id=turn.session_id)
        try:
            async for chunk in self._chat.stream_chunks(
                turn.request, persona, intimate_allowed=intimate_allowed, context=context, media_gate=media_gate
            ):
                if chunk.type == StreamChunkType.CRISIS and chunk.content:
                    # Saved as part of the reply, so a reload still shows the resources the user was given.
                    crisis_turn = True
                    text.append(chunk.content + "\n\n")
                elif chunk.type == StreamChunkType.TOKEN and chunk.content:
                    text.append(chunk.content)
                elif chunk.type == StreamChunkType.IMAGE and chunk.content:
                    media = (chunk.content, "image")
                elif chunk.type == StreamChunkType.VIDEO and chunk.content:
                    media = (chunk.content, "video")
                elif chunk.type in (StreamChunkType.DONE, StreamChunkType.ERROR) and (text or media):
                    reply_text = "".join(text).strip() if crisis_turn else "".join(text)
                    await self._messages.add(
                        session_id=turn.session_id,
                        role="assistant",
                        content=reply_text,
                        token_count=tokens_for_chars(len(reply_text)) or None,
                        media_url=media[0] if media else None,
                        media_type=media[1] if media else None,
                    )
                    await self._commit()
                    if not crisis_turn:  # a disclosure is not mined for "facts", and is never sent to an extractor
                        self._learn_from(turn, "".join(text), persona, user_id)
                    self._summarize(turn, persona, user_id)
                    text, media = [], None  # saved: do not save twice
                yield chunk
        finally:
            # A client that disconnects mid-reply closes this generator before the closing chunk. What was already
            # generated was paid for (it is metered) and the user may have read it, so it is saved too. Shielded:
            # cancellation must not abort the write.
            if text or media:
                partial = "".join(text).strip() if crisis_turn else "".join(text)
                if partial or media:
                    await asyncio.shield(self._save_partial(turn.session_id, partial, media))
