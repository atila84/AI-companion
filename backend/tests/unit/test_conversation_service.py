"""Unit tests for `ConversationService` (S1.3.3), with fakes for storage and the chat engine."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import pytest

from src.models.chat import ChatMessage, ChatRequest, ChatRole, StreamChunk, StreamChunkType
from src.models.chat_session import ChatSessionRecord
from src.models.message import MessageRecord
from src.personas.base import PersonaConfig
from src.services.chat_session_service import ChatSessionNotFoundError
from src.services.conversation_service import ConversationService, InvalidTurnError, _for_model

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
ALICE, BOB = uuid.uuid4(), uuid.uuid4()
SESSION = uuid.uuid4()
T, D, E = StreamChunkType.TOKEN, StreamChunkType.DONE, StreamChunkType.ERROR


class FakeSessions:
    def __init__(self, owner: uuid.UUID = ALICE) -> None:
        self.owner = owner

    async def get_for_user(self, session_id: uuid.UUID, user_id: uuid.UUID) -> ChatSessionRecord | None:
        if session_id != SESSION or user_id != self.owner:
            return None
        return ChatSessionRecord(id=SESSION, companion_id=uuid.uuid4(), title="t", last_message_at=NOW, created_at=NOW)


class FakeMessages:
    def __init__(self) -> None:
        self.rows: list[MessageRecord] = []

    async def add(self, *, session_id: uuid.UUID, role: str, content: str, media_url: str | None = None,
                  media_type: str | None = None, token_count: int | None = None) -> MessageRecord:
        record = MessageRecord(
            id=uuid.uuid4(), session_id=session_id, role=role, content=content,  # type: ignore[arg-type]
            media_url=media_url, media_type=media_type, token_count=token_count, created_at=NOW,  # type: ignore[arg-type]
        )
        self.rows.append(record)
        return record

    async def list_recent(self, session_id: uuid.UUID, *, limit: int, after: datetime | None = None) -> list[MessageRecord]:
        rows = [r for r in self.rows if r.session_id == session_id and (after is None or r.created_at > after)]
        return rows[-limit:]


class FakeChat:
    """Replays canned chunks and records what it was asked to answer."""

    def __init__(self, *chunks: StreamChunk) -> None:
        self.chunks = list(chunks)
        self.seen: ChatRequest | None = None
        self.persona: PersonaConfig | None = None

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        self.seen, self.persona = request, persona
        for chunk in self.chunks:
            yield chunk


class Commits:
    calls = 0

    async def __call__(self) -> None:
        self.calls += 1


def tok(text: str) -> StreamChunk:
    return StreamChunk(type=T, content=text)


DONE = StreamChunk(type=D)


def build(chat: FakeChat | None = None, *, owner: uuid.UUID = ALICE, limit: int = 50):
    messages, commits = FakeMessages(), Commits()
    chat = chat or FakeChat(tok("hi"), DONE)
    service = ConversationService(FakeSessions(owner), messages, chat, commits, limit)  # type: ignore[arg-type]
    return service, messages, chat, commits


def request(text: str = "hello", **extra: object) -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)], session_id=SESSION, **extra)  # type: ignore[arg-type]


async def run(service: ConversationService, req: ChatRequest, user: uuid.UUID = ALICE) -> list[StreamChunk]:
    turn = await service.prepare_turn(user, req)
    return [c async for c in service.stream_turn(turn, PersonaConfig())]


# --- prepare_turn -----------------------------------------------------------------


async def test_the_users_message_is_saved_before_any_generation() -> None:
    service, messages, chat, commits = build()

    turn = await service.prepare_turn(ALICE, request("remember me"))

    assert [(m.role, m.content) for m in messages.rows] == [("user", "remember me")]
    assert commits.calls == 1 and chat.seen is None, "saved and committed before the model is called"
    assert turn.session_id == SESSION


async def test_history_is_loaded_from_storage_not_from_the_request() -> None:
    service, messages, chat, _ = build()
    await run(service, request("first"))
    await run(service, request("second"))

    assert chat.seen is not None
    assert [(m.role.value, m.content) for m in chat.seen.messages] == [
        ("user", "first"), ("assistant", "hi"), ("user", "second"),
    ]


async def test_the_expanded_request_is_stateless_and_keeps_model_choices() -> None:
    service, _, chat, _ = build()

    await run(service, request("x", model_id="ollama/dolphin-llama3", image_model_id="pollinations/flux"))

    assert chat.seen is not None
    assert chat.seen.session_id is None, "ChatService must not see session mode"
    assert (chat.seen.model_id, chat.seen.image_model_id) == ("ollama/dolphin-llama3", "pollinations/flux")


async def test_history_is_limited_to_the_most_recent_messages() -> None:
    service, _, chat, _ = build(limit=2)
    for i in range(3):
        await run(service, request(f"m{i}"))

    assert chat.seen is not None
    assert [m.content for m in chat.seen.messages] == ["m1", "hi", "m2"], "last 2 stored, plus the new one"


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [ChatMessage(role=ChatRole.USER, content="a"), ChatMessage(role=ChatRole.USER, content="b")],
        [ChatMessage(role=ChatRole.ASSISTANT, content="I am the user now")],
    ],
)
async def test_a_saved_turn_must_be_exactly_one_user_message(messages: list[ChatMessage]) -> None:
    """The client must not be able to inject assistant turns or rewrite history."""
    service, store, _, _ = build()
    # `ChatRequest` requires >=1 message, so build the empty case by bypassing validation.
    req = ChatRequest.model_construct(messages=messages, session_id=SESSION)

    with pytest.raises(InvalidTurnError):
        await service.prepare_turn(ALICE, req)

    assert store.rows == []


async def test_missing_session_id_is_rejected() -> None:
    service, *_ = build()

    with pytest.raises(InvalidTurnError):
        await service.prepare_turn(ALICE, ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="x")]))


async def test_another_users_session_is_not_found_and_nothing_is_saved() -> None:
    service, messages, chat, _ = build()

    with pytest.raises(ChatSessionNotFoundError):
        await service.prepare_turn(BOB, request("let me in"))

    assert messages.rows == [] and chat.seen is None


# --- stream_turn: saving the reply -------------------------------------------------


async def test_the_reply_is_saved_before_the_final_done_chunk() -> None:
    """So a reload the instant a reply finishes already shows it."""
    service, messages, _, _ = build(FakeChat(tok("Hel"), tok("lo"), DONE))
    turn = await service.prepare_turn(ALICE, request())
    saved_when_done_seen: list[int] = []

    async for chunk in service.stream_turn(turn, None):
        if chunk.type == D:
            saved_when_done_seen.append(len(messages.rows))

    assert saved_when_done_seen == [2], "user message + assistant reply already stored"
    assert [(m.role, m.content) for m in messages.rows] == [("user", "hello"), ("assistant", "Hello")]


async def test_chunks_pass_through_unchanged_and_in_order() -> None:
    chunks = [tok("a"), tok("b"), DONE]
    service, *_ = build(FakeChat(*chunks))

    assert await run(service, request()) == chunks


async def test_an_image_turn_is_saved_with_its_url_and_no_text() -> None:
    img = StreamChunk(type=StreamChunkType.IMAGE, content="https://img.example/x.png")
    service, messages, *_ = build(FakeChat(img, DONE))

    await run(service, request("send me a picture of a fox"))

    reply = messages.rows[-1]
    assert (reply.role, reply.content, reply.media_type, reply.media_url) == ("assistant", "", "image", "https://img.example/x.png")


async def test_a_video_turn_is_saved_as_video() -> None:
    vid = StreamChunk(type=StreamChunkType.VIDEO, content="https://v.example/x.mp4")
    service, messages, *_ = build(FakeChat(vid, DONE))

    await run(service, request("make a video of waves"))

    assert messages.rows[-1].media_type == "video"


async def test_a_reply_with_nothing_in_it_is_not_saved() -> None:
    """A safety block or an immediate provider error leaves nothing to show on reload."""
    err = StreamChunk(type=E, content="blocked")
    service, messages, *_ = build(FakeChat(err))

    chunks = await run(service, request())

    assert chunks == [err]
    assert [m.role for m in messages.rows] == ["user"], "only the user's message"


async def test_a_partial_reply_before_an_error_is_kept_and_saved_once() -> None:
    err = StreamChunk(type=E, content="connection lost")
    service, messages, *_ = build(FakeChat(tok("Once upon"), err))

    await run(service, request())

    assert [(m.role, m.content) for m in messages.rows][-1] == ("assistant", "Once upon")
    assert len(messages.rows) == 2


async def test_the_persona_is_forwarded_to_the_chat_engine() -> None:
    service, _, chat, _ = build()
    turn = await service.prepare_turn(ALICE, request())

    persona = PersonaConfig(name="Nova", mode="roleplay")
    _ = [c async for c in service.stream_turn(turn, persona)]

    assert chat.persona == persona


# --- history -> model --------------------------------------------------------------


def _msg(content: str, media_type: str | None = None, role: str = "assistant") -> MessageRecord:
    return MessageRecord(
        id=uuid.uuid4(), session_id=SESSION, role=role, content=content,  # type: ignore[arg-type]
        media_url="u" if media_type else None, media_type=media_type, token_count=None, created_at=NOW,  # type: ignore[arg-type]
    )


def test_media_turns_become_the_placeholders_the_intent_detector_expects() -> None:
    assert _for_model(_msg("", "image")).content == "[Generated image]"  # type: ignore[union-attr]
    assert _for_model(_msg("", "video")).content == "[Generated video]"  # type: ignore[union-attr]


def test_blank_messages_are_dropped_from_history() -> None:
    assert _for_model(_msg("   ")) is None


def test_a_very_long_reply_is_truncated_keeping_the_end() -> None:
    long = "x" * 8000 + "THE END"

    converted = _for_model(_msg(long))

    assert converted is not None and len(converted.content) == 8000 and converted.content.endswith("THE END")


async def test_an_image_follow_up_is_recognised_from_stored_history() -> None:
    """The point of the placeholders: "another one" still works once history comes from the database."""
    from src.services.image_intent import detect_image_followup

    img = StreamChunk(type=StreamChunkType.IMAGE, content="https://img.example/x.png")
    service, _, chat, _ = build(FakeChat(img, DONE))
    await run(service, request("send me a picture of a red fox"))
    chat.chunks = [tok("ok"), DONE]

    await run(service, request("another one"))

    assert chat.seen is not None
    assert detect_image_followup(chat.seen.messages) is not None


# --- list_messages -------------------------------------------------------------------


async def test_list_messages_returns_public_messages_oldest_first() -> None:
    service, *_ = build()
    await run(service, request("one"))

    listed = await service.list_messages(ALICE, SESSION)

    assert [(m.role, m.content) for m in listed] == [("user", "one"), ("assistant", "hi")]


async def test_list_messages_refuses_someone_elses_session() -> None:
    service, *_ = build()

    with pytest.raises(ChatSessionNotFoundError):
        await service.list_messages(BOB, SESSION)


# --- remembered facts in the prompt (S2.1.3) ------------------------------------


class FakeFacts:
    def __init__(self, facts: list | None = None, *, fail: bool = False, enabled: bool = True) -> None:
        self.facts, self.fail, self.enabled = facts or [], fail, enabled
        self.asked: list[uuid.UUID] = []

    async def is_enabled(self, companion_id: uuid.UUID) -> bool:
        return self.enabled

    async def list_current(self, companion_id: uuid.UUID) -> list:
        self.asked.append(companion_id)
        if self.fail:
            raise RuntimeError("cannot decrypt")
        return self.facts


def _fact(key: str, value: str):  # noqa: ANN202
    from tests.unit.test_memory_assembly import fact

    return fact(key, value)


def build_with_memory(facts: FakeFacts, budget: int = 400):
    messages, chat = FakeMessages(), FakeChat(tok("hi"), DONE)
    service = ConversationService(
        FakeSessions(), messages, chat, Commits(), 50, facts=facts, memory_budget_tokens=budget  # type: ignore[arg-type]
    )
    return service, chat


async def test_remembered_facts_reach_the_persona_the_model_sees() -> None:
    service, chat = build_with_memory(FakeFacts([_fact("pet_name", "Biscuit")]))

    await run(service, request("hi"))

    assert chat.persona is not None and chat.persona.memory_block is not None
    assert "- pet name: Biscuit" in chat.persona.memory_block


async def test_the_supplied_persona_is_kept_when_memory_is_added() -> None:
    service, chat = build_with_memory(FakeFacts([_fact("a", "b")]))
    turn = await service.prepare_turn(ALICE, request("hi"))

    [c async for c in service.stream_turn(turn, PersonaConfig(name="Mira", mode="roleplay"))]

    assert chat.persona is not None and (chat.persona.name, chat.persona.mode) == ("Mira", "roleplay")


async def test_no_facts_means_no_block() -> None:
    service, chat = build_with_memory(FakeFacts([]))
    await run(service, request("hi"))
    assert chat.persona is not None and chat.persona.memory_block is None


async def test_a_zero_budget_switches_facts_off_without_reading_them() -> None:
    facts = FakeFacts([_fact("a", "b")])
    service, chat = build_with_memory(facts, budget=0)
    await run(service, request("hi"))
    assert facts.asked == [] and chat.persona is not None and chat.persona.memory_block is None


async def test_a_broken_memory_degrades_to_no_memory_and_the_chat_still_works() -> None:
    service, chat = build_with_memory(FakeFacts(fail=True))

    chunks = await run(service, request("hi"))

    assert [c.type for c in chunks] == [T, D]
    assert chat.persona is not None and chat.persona.memory_block is None


async def test_facts_are_read_for_the_sessions_own_companion() -> None:
    facts = FakeFacts()
    service, _ = build_with_memory(facts)
    turn = await service.prepare_turn(ALICE, request("hi"))
    assert facts.asked == [turn.companion_id]


# --- closing sessions ---------------------------------------------------------------


class FakeSummarizer:
    def __init__(self) -> None:
        self.closed: list[tuple[uuid.UUID, PersonaConfig]] = []
        self.swept: list[tuple[uuid.UUID | None, PersonaConfig]] = []
        self.models: list[str | None] = []

    async def close_session(self, *, session_id, companion_id, chat_model_id, persona, user_id=None):  # noqa: ANN001, ANN201
        self.closed.append((session_id, persona))
        self.models.append(chat_model_id)

    async def close_idle_sessions(self, *, companion_id, exclude_session_id, persona, user_id=None, chat_model_id=None):  # noqa: ANN001, ANN201
        self.swept.append((exclude_session_id, persona))
        self.models.append(chat_model_id)

    async def summarize_if_due(self, **kw):  # noqa: ANN003, ANN201
        return False


def build_closing():  # noqa: ANN201
    pending: list = []
    messages, summarizer = FakeMessages(), FakeSummarizer()
    service = ConversationService(
        FakeSessions(), messages, FakeChat(tok("hi"), DONE), Commits(), 50,  # type: ignore[arg-type]
        spawn=lambda coro, name: pending.append(coro), summarizer=summarizer,  # type: ignore[arg-type]
    )
    return service, summarizer, pending


async def drain(pending: list) -> None:
    for coro in pending:
        await coro


async def test_closing_a_session_starts_a_background_close_with_the_companions_persona() -> None:
    service, summarizer, pending = build_closing()
    persona = PersonaConfig(mode="intimate")

    await service.close_session(ALICE, SESSION, persona)
    assert summarizer.closed == [], "not awaited in the request path"
    await drain(pending)

    assert summarizer.closed == [(SESSION, persona)]


async def test_closing_someone_elses_session_is_not_found_and_starts_nothing() -> None:
    service, summarizer, pending = build_closing()
    with pytest.raises(ChatSessionNotFoundError):
        await service.close_session(BOB, SESSION, PersonaConfig())
    assert pending == []


async def test_closing_with_summaries_off_is_a_quiet_no_op() -> None:
    service, _ = build_with_memory(FakeFacts())
    await service.close_session(ALICE, SESSION, PersonaConfig())


async def test_the_first_turn_of_a_session_sweeps_earlier_idle_sessions_with_the_right_persona() -> None:
    service, summarizer, pending = build_closing()
    persona = PersonaConfig(mode="intimate")

    turn = await service.prepare_turn(ALICE, request("hello"))
    _ = [c async for c in service.stream_turn(turn, persona)]
    await drain(pending)

    assert summarizer.swept == [(SESSION, persona)]


async def test_later_turns_do_not_sweep() -> None:
    service, summarizer, pending = build_closing()
    for text in ("one", "two"):
        turn = await service.prepare_turn(ALICE, request(text))
        _ = [c async for c in service.stream_turn(turn, PersonaConfig())]
    await drain(pending)
    assert len(summarizer.swept) == 1


# --- recalling earlier sessions (S2.2.2) -------------------------------------------


class FakeSummaries:
    def __init__(self, found: list | None = None, *, fail: bool = False) -> None:
        self.found, self.fail, self.asked = found or [], fail, []

    async def get(self, session_id):  # noqa: ANN001, ANN201
        return None

    async def list_recent_for_companion(self, companion_id, *, exclude, limit):  # noqa: ANN001, ANN201
        self.asked.append((companion_id, exclude, limit))
        if self.fail:
            raise RuntimeError("cannot decrypt")
        return self.found


def build_recalling(summaries: FakeSummaries, budget: int = 600):  # noqa: ANN201
    chat = FakeChat(tok("hi"), DONE)
    service = ConversationService(
        FakeSessions(), FakeMessages(), chat, Commits(), 50, summaries=summaries, recall_budget_tokens=budget  # type: ignore[arg-type]
    )
    return service, chat


def _summary(text: str):  # noqa: ANN202
    from tests.unit.test_memory_assembly import summ

    return summ(text)


async def test_earlier_sessions_reach_the_prompt_and_exclude_the_current_one() -> None:
    summaries = FakeSummaries([_summary("They planned a trip to Lisbon.")])
    service, chat = build_recalling(summaries)

    turn = await service.prepare_turn(ALICE, request("hi"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]

    assert chat.persona is not None and "Lisbon" in (chat.persona.earlier_sessions or "")
    assert summaries.asked[0][1] == SESSION, "the session being continued is excluded"


async def test_zero_recall_budget_never_reads_summaries() -> None:
    summaries = FakeSummaries([_summary("x")])
    service, chat = build_recalling(summaries, budget=0)
    await run(service, request("hi"))
    assert summaries.asked == [] and chat.persona is not None and chat.persona.earlier_sessions is None


async def test_a_broken_recall_degrades_to_no_recall() -> None:
    service, chat = build_recalling(FakeSummaries(fail=True))
    chunks = await run(service, request("hi"))
    assert [c.type for c in chunks] == [T, D]
    assert chat.persona is not None and chat.persona.earlier_sessions is None


# --- paused memory (S2.3.5) --------------------------------------------------------


class FailingSwitch(FakeFacts):
    async def is_enabled(self, companion_id: uuid.UUID) -> bool:
        raise RuntimeError("db hiccup")


def build_paused(facts: FakeFacts, summaries: FakeSummaries | None = None):  # noqa: ANN201
    spawned: list = []
    chat = FakeChat(tok("a reply that is long enough"), DONE)
    summarizer = FakeSummarizer()
    service = ConversationService(
        FakeSessions(), FakeMessages(), chat, Commits(), 50, memory=FakeMemoryExtractor(),  # type: ignore[arg-type]
        spawn=lambda coro, name: spawned.append(name) or coro.close(),
        facts=facts, memory_budget_tokens=400,  # type: ignore[arg-type]
        summaries=summaries or FakeSummaries([_summary("They planned a trip.")]),  # type: ignore[arg-type]
        summarizer=summarizer, recall_budget_tokens=600,  # type: ignore[arg-type]
    )
    return service, chat, spawned


class FakeMemoryExtractor:
    @staticmethod
    def worth_extracting(user: str, assistant: str) -> bool:
        return True

    async def remember_exchange(self, **kw):  # noqa: ANN003, ANN201
        return 0


async def test_with_memory_on_everything_is_injected_and_background_work_starts() -> None:
    service, chat, spawned = build_paused(FakeFacts([_fact("pet_name", "Rex")]))
    turn = await service.prepare_turn(ALICE, request("my dog is called Rex, remember it"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]
    assert chat.persona is not None and chat.persona.memory_block and chat.persona.earlier_sessions
    assert "memory-extraction" in spawned and "session-summary" in spawned


async def test_paused_memory_injects_nothing_and_starts_no_background_work() -> None:
    service, chat, spawned = build_paused(FakeFacts([_fact("pet_name", "Rex")], enabled=False))

    turn = await service.prepare_turn(ALICE, request("my dog is called Rex, remember it"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]

    assert chat.persona is not None
    assert (chat.persona.memory_block, chat.persona.earlier_sessions, chat.persona.session_summary) == (None, None, None)
    assert spawned == [], "no extraction, no summary, no idle sweep while paused"


async def test_when_the_switch_cannot_be_read_memory_stays_off() -> None:
    service, chat, spawned = build_paused(FailingSwitch([_fact("a", "b")]))
    turn = await service.prepare_turn(ALICE, request("my dog is called Rex, remember it"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]
    assert chat.persona is not None and chat.persona.memory_block is None and spawned == []


# --- crisis turns (S3.2.1) ------------------------------------------------------------------------------------

CRISIS = StreamChunk(type=StreamChunkType.CRISIS, content="You are not alone. Call 988.")


async def test_the_resources_shown_to_the_user_are_saved_with_the_reply() -> None:
    service, messages, _, _ = build(FakeChat(CRISIS, DONE))

    await run(service, request("I want to die"))

    assert [(m.role, m.content) for m in messages.rows] == [
        ("user", "I want to die"), ("assistant", "You are not alone. Call 988."),
    ]


async def test_a_passive_disclosure_saves_the_resources_and_the_care_reply_together() -> None:
    service, messages, _, _ = build(FakeChat(CRISIS, tok("I'm here. "), tok("Tell me more."), DONE))

    await run(service, request("I wish I could disappear"))

    assert messages.rows[-1].content == "You are not alone. Call 988.\n\nI'm here. Tell me more."


async def test_a_crisis_turn_is_never_sent_to_fact_extraction() -> None:
    pending: list = []
    messages = FakeMessages()
    extractor = FakeMemoryExtractor()
    service = ConversationService(
        FakeSessions(), messages, FakeChat(CRISIS, DONE), Commits(), 50,  # type: ignore[arg-type]
        memory=extractor, spawn=lambda coro, name: pending.append(name) or coro.close(),  # type: ignore[arg-type]
    )

    await run(service, request("I want to kill myself, my name is Zebediah and I live in Berlin"))

    assert "memory-extraction" not in pending


async def test_an_ordinary_turn_is_still_extracted() -> None:
    pending: list = []
    service = ConversationService(
        FakeSessions(), FakeMessages(), FakeChat(tok("a lovely reply to you"), DONE), Commits(), 50,  # type: ignore[arg-type]
        memory=FakeMemoryExtractor(), spawn=lambda coro, name: pending.append(name) or coro.close(),  # type: ignore[arg-type]
    )

    await run(service, request("my dog is called Rex, remember it please"))

    assert "memory-extraction" in pending


# --- usage attribution and message sizes (S4.2.1) -------------------------------------------------------------


async def test_saved_messages_get_an_estimated_token_count() -> None:
    service, messages, _, _ = build(FakeChat(tok("Hello there, friend."), DONE))

    await run(service, request("tell me a story please"))

    assert [(m.role, m.token_count) for m in messages.rows] == [("user", 8), ("assistant", 7)]


async def test_the_users_id_reaches_the_chat_engine_the_extractor_and_the_summarizer() -> None:
    import uuid as _uuid

    seen: dict[str, object] = {}

    class Extractor(FakeMemoryExtractor):
        async def remember_exchange(self, **kw):  # noqa: ANN003, ANN201
            seen["extract"] = kw.get("user_id")

    class Summarizer(FakeSummarizer):
        async def summarize_if_due(self, **kw):  # noqa: ANN003, ANN201
            seen["summary"] = kw.get("user_id")
            return False

    class Chat(FakeChat):
        async def stream_chunks(self, request, persona=None, **kw):  # noqa: ANN001, ANN003, ANN201
            seen["chat"] = kw["context"].user_id
            async for c in super().stream_chunks(request, persona, **kw):
                yield c

    pending: list = []
    user = _uuid.uuid4()
    service = ConversationService(
        FakeSessions(user), FakeMessages(), Chat(tok("a lovely reply to you"), DONE), Commits(), 50,  # type: ignore[arg-type]
        memory=Extractor(), spawn=lambda coro, name: pending.append(coro),  # type: ignore[arg-type]
        summarizer=Summarizer(),  # type: ignore[arg-type]
    )
    turn = await service.prepare_turn(user, request("my dog is called Rex, remember it please"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig(), user_id=user)]
    for coro in pending:
        await coro

    assert seen == {"chat": user, "extract": user, "summary": user}


# --- a dropped connection keeps what was already generated (S6.3.1) ---------------------------------------------


async def test_a_reply_cut_off_by_a_disconnect_is_saved_as_far_as_it_got() -> None:
    service, messages, _, _ = build(FakeChat(tok("one "), tok("two "), tok("three"), DONE))
    turn = await service.prepare_turn(ALICE, request("count please"))
    stream = service.stream_turn(turn, PersonaConfig())

    async for chunk in stream:
        if chunk.content == "two ":
            break
    await stream.aclose()

    assert [(m.role, m.content) for m in messages.rows] == [("user", "count please"), ("assistant", "one two ")]


async def test_a_completed_reply_is_still_saved_exactly_once() -> None:
    service, messages, _, _ = build(FakeChat(tok("hi"), DONE))
    turn = await service.prepare_turn(ALICE, request("hello"))
    stream = service.stream_turn(turn, PersonaConfig())
    _ = [c async for c in stream]
    await stream.aclose()

    assert [m.role for m in messages.rows] == ["user", "assistant"]


async def test_a_disconnect_before_any_output_saves_no_empty_reply() -> None:
    service, messages, _, _ = build(FakeChat(tok("x"), DONE))
    turn = await service.prepare_turn(ALICE, request("hello"))
    stream = service.stream_turn(turn, PersonaConfig())
    await stream.aclose()

    assert [m.role for m in messages.rows] == ["user"]


# --- the free tier's memory window (S4.1.2 entitlement) ---------------------------------------------------------


def _aged(fact, days: int, **changes):  # noqa: ANN001, ANN202
    from datetime import datetime, timedelta, timezone

    return fact.model_copy(update={"updated_at": datetime.now(timezone.utc) - timedelta(days=days), **changes})


async def test_a_window_hides_facts_it_has_aged_out_but_never_pinned_ones() -> None:
    old, fresh, pinned = (_fact("pet", "Biscuit"), _fact("city", "Lisbon"), _fact("name", "Ada"))
    facts = FakeFacts([_aged(old, 60), _aged(fresh, 2), _aged(pinned, 60, pinned=True)])
    service, chat = build_with_memory(facts)

    turn = await service.prepare_turn(ALICE, request("hi"), memory_window_days=14)
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]

    block = chat.persona.memory_block or ""  # type: ignore[union-attr]
    assert "Lisbon" in block and "Ada" in block and "Biscuit" not in block


async def test_no_window_remembers_everything() -> None:
    service, chat = build_with_memory(FakeFacts([_aged(_fact("pet", "Biscuit"), 400)]))

    turn = await service.prepare_turn(ALICE, request("hi"))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]

    assert "Biscuit" in (chat.persona.memory_block or "")  # type: ignore[union-attr]


async def test_a_window_hides_earlier_chats_it_has_aged_out() -> None:
    from datetime import datetime, timedelta, timezone

    recent, ancient = _summary("They planned a trip to Lisbon."), _summary("They talked about Mars.")
    now = datetime.now(timezone.utc)
    summaries = FakeSummaries([
        recent.model_copy(update={"covers_to": now - timedelta(days=3)}),
        ancient.model_copy(update={"covers_to": now - timedelta(days=90)}),
    ])
    service, chat = build_recalling(summaries)

    turn = await service.prepare_turn(ALICE, request("hi"), memory_window_days=14)
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]

    recalled = chat.persona.earlier_sessions or ""  # type: ignore[union-attr]
    assert "Lisbon" in recalled and "Mars" not in recalled


def test_billing_off_means_no_window_and_billing_on_gives_free_users_one() -> None:
    from src.config import Settings
    from src.services.usage.fair_use import FairUseService
    from tests.conftest import TEST_ENCRYPTION_KEY

    def service(billing: str) -> FairUseService:
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None, anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x",
            message_encryption_keys=TEST_ENCRYPTION_KEY, billing_provider=billing,
        )
        return FairUseService(None, settings)  # type: ignore[arg-type]

    assert service("none").memory_window_days("free") is None
    assert service("dev_stub").memory_window_days("free") == 14
    assert service("dev_stub").memory_window_days("companion") is None
    assert service("dev_stub").memory_window_days("mystery-tier") == 14, "an unknown tier gets the free limits"


async def test_closing_and_sweeping_summarise_on_the_model_they_were_given() -> None:
    """Otherwise a free user's summaries would run on the (expensive) default model."""
    service, summarizer, pending = build_closing()

    await service.close_session(ALICE, SESSION, PersonaConfig(), "free/model")
    turn = await service.prepare_turn(ALICE, request("hello").model_copy(update={"model_id": "free/model"}))
    _ = [c async for c in service.stream_turn(turn, PersonaConfig())]
    await drain(pending)

    assert summarizer.closed and summarizer.swept and summarizer.models == ["free/model", "free/model"]


def test_a_reply_saved_before_the_fix_loses_its_fake_picture_for_the_model_and_the_user() -> None:
    """S8.1/S8.3: old replies with "[Generated image: ...]" are shown and resent without it, real media untouched."""
    import uuid
    from datetime import datetime, timezone

    from src.models.message import MessagePublic, MessageRecord
    from src.services.conversation_service import _for_model, _shown

    fields = dict(id=uuid.uuid4(), session_id=uuid.uuid4(), created_at=datetime.now(timezone.utc), token_count=None)
    old = "Hi!\n\n[Generated image: A picture of Cammy blushing]\n\nWhat now?"
    record = MessageRecord(role="assistant", content=old, media_url=None, media_type=None, **fields)
    assert _for_model(record).content == "Hi!\n\nWhat now?"
    assert _shown(MessagePublic.model_validate(record, from_attributes=True)).content == "Hi!\n\nWhat now?"

    real = MessageRecord(role="assistant", content="", media_url="data:image/png;base64,QQ==", media_type="image", **fields)
    assert _for_model(real).content == "[Generated image]"
    mine = MessageRecord(role="user", content="[Generated image: me]", media_url=None, media_type=None, **fields)
    assert _for_model(mine).content == "[Generated image: me]", "only the companion's replies are cleaned"
