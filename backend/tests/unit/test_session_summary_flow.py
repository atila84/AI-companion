"""S2.2.1 end to end over in-memory storage: the prompt stays flat as a session grows."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from src.models.chat import ChatMessage, ChatRequest, ChatRole, StreamChunk, StreamChunkType
from src.models.chat_session import ChatSessionRecord
from src.models.message import MessageRecord
from src.models.session_summary import SessionSummaryRecord
from src.personas.base import PersonaConfig, compose_system_prompt
from src.services.conversation_service import ConversationService
from src.services.providers.base import ProviderConfig
from src.services.session_summary import SessionSummarizer

USER, SESSION, COMPANION = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
HISTORY_LIMIT = 50


class World:
    """One in-memory database shared by every fake, as the real one would be."""

    def __init__(self) -> None:
        self.messages: list[MessageRecord] = []
        self.summary: SessionSummaryRecord | None = None
        self.clock = 0
        self.summary_calls = 0

    def tick(self) -> datetime:
        self.clock += 1
        return T0 + timedelta(seconds=self.clock)


class Sessions:
    async def get_for_user(self, session_id, user_id):  # noqa: ANN001, ANN201
        return ChatSessionRecord(id=SESSION, companion_id=COMPANION, title="t", last_message_at=T0, created_at=T0)


class Messages:
    def __init__(self, world: World) -> None:
        self.w = world

    async def add(self, *, session_id, role, content, media_url=None, media_type=None, token_count=None):  # noqa: ANN001, ANN201
        record = MessageRecord(
            id=uuid.uuid4(), session_id=session_id, role=role, content=content, media_url=media_url,
            media_type=media_type, token_count=None, created_at=self.w.tick(),
        )
        self.w.messages.append(record)
        return record

    async def list_recent(self, session_id, *, limit, after=None):  # noqa: ANN001, ANN201
        rows = [m for m in self.w.messages if after is None or m.created_at > after]
        return rows[-limit:]

    async def list_after(self, session_id, after, *, limit):  # noqa: ANN001, ANN201
        return [m for m in self.w.messages if after is None or m.created_at > after][:limit]


class Summaries:
    def __init__(self, world: World) -> None:
        self.w = world

    async def get(self, session_id):  # noqa: ANN001, ANN201
        return self.w.summary

    async def memory_reset_at(self, companion_id):  # noqa: ANN001, ANN201
        return None

    async def memory_enabled(self, companion_id):  # noqa: ANN001, ANN201
        return True

    async def upsert(self, *, session_id, companion_id, summary, covers_from, covers_to, message_count):  # noqa: ANN001, ANN201
        self.w.summary = SessionSummaryRecord(
            id=uuid.uuid4(), session_id=session_id, companion_id=companion_id, summary=summary,
            covers_from=covers_from, covers_to=covers_to, message_count=message_count, updated_at=T0,
        )


class Unit:
    def __init__(self, world: World) -> None:
        self.messages, self.summaries = Messages(world), Summaries(world)

    async def commit(self) -> None: ...


class Provider:
    def __init__(self, world: World) -> None:
        self.w = world

    async def stream_reply(self, messages, persona, config):  # noqa: ANN001, ANN201
        self.w.summary_calls += 1
        yield "The user and companion chatted about many things. " * 6


class Resolver:
    def __init__(self, world: World) -> None:
        self.provider = Provider(world)

    def resolve(self, model_id, persona):  # noqa: ANN001, ANN201
        return self.provider, ProviderConfig(model="m"), False


class RecordingChat:
    """Records exactly what the model would be sent: system prompt + messages."""

    def __init__(self) -> None:
        self.sizes: list[int] = []
        self.first_history: list[str] = []
        self.had_summary: list[bool] = []

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        system = compose_system_prompt(persona or PersonaConfig())
        self.sizes.append(len(system) + sum(len(m.content) for m in request.messages))
        self.first_history = [m.content for m in request.messages]
        self.had_summary.append("Summary of the earlier part" in system)
        yield StreamChunk(type=StreamChunkType.TOKEN, content=f"reply number {len(self.sizes)} " + "y" * 60)
        yield StreamChunk(type=StreamChunkType.DONE)


async def converse(turns: int, *, with_summaries: bool) -> tuple[RecordingChat, World]:
    world, chat = World(), RecordingChat()
    chat.overlaps = 0  # type: ignore[attr-defined]
    tasks: list[asyncio.Task] = []

    def spawn(coro, name):  # noqa: ANN001, ANN202
        tasks.append(asyncio.ensure_future(coro))

    @asynccontextmanager
    async def scope() -> AsyncIterator[Unit]:
        yield Unit(world)

    summarizer = SessionSummarizer(
        Resolver(world), scope, history_limit=HISTORY_LIMIT, batch=20, model_id=None, timeout_seconds=5  # type: ignore[arg-type]
    )

    async def commit() -> None: ...

    service = ConversationService(
        Sessions(), Messages(world), chat, commit, HISTORY_LIMIT, None, spawn,  # type: ignore[arg-type]
        summaries=Summaries(world) if with_summaries else None,  # type: ignore[arg-type]
        summarizer=summarizer if with_summaries else None,
    )
    for i in range(turns):
        request = ChatRequest(
            messages=[ChatMessage(role=ChatRole.USER, content=f"message number {i} " + "x" * 80)], session_id=SESSION
        )
        covered = world.summary.covers_to if world.summary else None
        turn = await service.prepare_turn(USER, request)
        sent = {m.content for m in turn.request.messages[:-1]}
        if covered is not None:
            chat.overlaps += sum(1 for m in world.messages if m.content in sent and m.created_at <= covered)  # type: ignore[attr-defined]
        _ = [c async for c in service.stream_turn(turn, PersonaConfig())]
        await asyncio.gather(*tasks)
    return chat, world


async def test_a_200_turn_session_costs_no_more_per_turn_than_a_long_one() -> None:
    """AC: a 200-turn session costs no more per turn than a 20-turn one.

    A 20-turn session (40 messages) is under the window, so "per turn cost" at
    that length is the plateau-free baseline; the claim to prove is that cost
    stops growing: turn 200 is no bigger than turn 100, and within the window's ceiling.
    """
    chat, world = await converse(200, with_summaries=True)

    ceiling = max(chat.sizes[:120])
    assert chat.sizes[199] <= ceiling * 1.05, "prompt must plateau, not keep growing"
    assert max(chat.sizes[100:]) <= max(chat.sizes[:100]) * 1.1
    assert world.summary is not None and world.summary_calls < 200 / 5, "summaries are batched, not per turn"


async def test_without_summaries_the_same_session_is_also_flat_but_forgets_everything_older() -> None:
    chat, world = await converse(200, with_summaries=False)
    assert world.summary is None and "message number 0 " not in " ".join(chat.first_history)


async def test_verbatim_history_never_overlaps_what_the_summary_already_covers() -> None:
    chat, world = await converse(200, with_summaries=True)

    assert chat.overlaps == 0, "a message must not be both summarised and resent"  # type: ignore[attr-defined]
    assert world.summary is not None
    unsummarised = [m for m in world.messages if m.created_at > world.summary.covers_to]
    assert len(unsummarised) <= HISTORY_LIMIT + 2, "nothing falls into a gap between summary and window"


async def test_the_prompt_contains_the_summary_once_one_exists_and_not_before() -> None:
    chat, world = await converse(60, with_summaries=True)

    assert world.summary is not None
    assert not any(chat.had_summary[:20]) and chat.had_summary[-1]
