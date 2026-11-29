"""Integration tests for session summaries (S2.2.1) on real Postgres."""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_chat_service, get_memory_extractor, get_session_summarizer
from src.db import get_session
from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.personas.base import PersonaConfig, compose_system_prompt
from src.repositories.encryption import FernetCipher
from src.repositories.message_repository import MessageRepository
from src.repositories.summary_repository import SessionSummaryRepository
from tests.conftest import TEST_ENCRYPTION_KEY

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


class RecordingChat:
    def __init__(self) -> None:
        self.calls: list[tuple[ChatRequest, PersonaConfig | None]] = []

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        self.calls.append((request, persona))
        yield StreamChunk(type=StreamChunkType.TOKEN, content="ok")
        yield StreamChunk(type=StreamChunkType.DONE)

    async def stream_response(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[str]:
        from src.utils.sse import format_sse

        async for chunk in self.stream_chunks(request, persona):
            yield format_sse(chunk)


@pytest.fixture
async def chat() -> RecordingChat:
    return RecordingChat()


@pytest.fixture
async def app(db_session: AsyncSession, chat: RecordingChat):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.session_summaries')"))).scalar():
        pytest.skip("session_summaries table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_chat_service] = lambda: chat
    app.dependency_overrides[get_memory_extractor] = lambda: None
    app.dependency_overrides[get_session_summarizer] = lambda: None
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_chat_service, get_memory_extractor, get_session_summarizer):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await http.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def ids(client: httpx.AsyncClient) -> tuple[uuid.UUID, uuid.UUID]:
    session = (await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"]
    companion = (await client.get("/api/companions")).json()[0]["id"]
    return uuid.UUID(session), uuid.UUID(companion)


async def test_a_summary_round_trips_encrypted_and_is_replaced_not_duplicated(client, db_session) -> None:
    session_id, companion_id = await ids(client)
    messages = MessageRepository(db_session, CIPHER)
    first, last = await messages.add(session_id=session_id, role="user", content="a"), await messages.add(
        session_id=session_id, role="assistant", content="b"
    )
    repo = SessionSummaryRepository(db_session, CIPHER)
    assert await repo.get(session_id) is None

    await repo.upsert(session_id=session_id, companion_id=companion_id, summary="They talked about Lisbon.",
                      covers_from=first.created_at, covers_to=last.created_at, message_count=2)
    await repo.upsert(session_id=session_id, companion_id=companion_id, summary="They talked about Porto.",
                      covers_from=first.created_at, covers_to=last.created_at, message_count=4)

    stored = await repo.get(session_id)
    assert stored is not None and stored.summary == "They talked about Porto." and stored.message_count == 4
    raw = (await db_session.execute(text("select summary_ciphertext from session_summaries"))).scalars().all()
    assert len(raw) == 1 and "Porto" not in raw[0], "one row per session, encrypted at rest"


async def test_message_queries_honour_the_summary_cursor(client, db_session) -> None:
    session_id, _ = await ids(client)
    messages = MessageRepository(db_session, CIPHER)
    saved = [await messages.add(session_id=session_id, role="user", content=f"m{i}") for i in range(6)]
    cursor = saved[2].created_at

    assert [m.content for m in await messages.list_after(session_id, cursor, limit=10)] == ["m3", "m4", "m5"]
    assert [m.content for m in await messages.list_after(session_id, None, limit=2)] == ["m0", "m1"]
    assert [m.content for m in await messages.list_recent(session_id, limit=2, after=cursor)] == ["m4", "m5"]
    assert [m.content for m in await messages.list_recent(session_id, limit=10, after=cursor)] == ["m3", "m4", "m5"]


async def test_deleting_the_session_deletes_its_summary(client, db_session) -> None:
    session_id, companion_id = await ids(client)
    messages = MessageRepository(db_session, CIPHER)
    m = await messages.add(session_id=session_id, role="user", content="a")
    await SessionSummaryRepository(db_session, CIPHER).upsert(
        session_id=session_id, companion_id=companion_id, summary="s", covers_from=m.created_at,
        covers_to=m.created_at, message_count=1,
    )

    await client.delete(f"/api/sessions/{session_id}", headers=csrf(client))

    assert (await db_session.execute(text("select count(*) from session_summaries"))).scalar() == 0


async def test_a_stored_summary_shapes_the_next_turn_and_trims_history(client, db_session, chat) -> None:
    session_id, companion_id = await ids(client)
    messages = MessageRepository(db_session, CIPHER)
    old = [await messages.add(session_id=session_id, role="user", content=f"old{i}") for i in range(3)]
    await SessionSummaryRepository(db_session, CIPHER).upsert(
        session_id=session_id, companion_id=companion_id, summary="They planned a trip to Lisbon.",
        covers_from=old[0].created_at, covers_to=old[-1].created_at, message_count=3,
    )
    await messages.add(session_id=session_id, role="assistant", content="fresh reply")

    await client.post(
        "/api/chat/stream",
        json={"session_id": str(session_id), "messages": [{"role": "user", "content": "so?"}]},
        headers=csrf(client),
    )

    request, persona = chat.calls[-1]
    assert [m.content for m in request.messages] == ["fresh reply", "so?"], "covered messages are not resent"
    assert persona is not None and "Lisbon" in compose_system_prompt(persona)


# --- closing sessions ---------------------------------------------------------------


class SpySummarizer:
    def __init__(self) -> None:
        self.closed: list[uuid.UUID] = []

    async def close_session(self, *, session_id, companion_id, chat_model_id, persona, user_id=None):  # noqa: ANN001, ANN201
        self.closed.append(session_id)
        return True

    async def close_idle_sessions(self, **kw):  # noqa: ANN003, ANN201
        return 0

    async def summarize_if_due(self, **kw):  # noqa: ANN003, ANN201
        return False


async def age(db: AsyncSession, session_id: uuid.UUID, minutes: int) -> None:
    await db.execute(
        text("update chat_sessions set last_message_at = now() - make_interval(mins => :m) where id = :id"),
        {"m": minutes, "id": session_id},
    )


async def fill(db: AsyncSession, session_id: uuid.UUID, n: int) -> list:
    repo = MessageRepository(db, CIPHER)
    return [await repo.add(session_id=session_id, role="user", content=f"m{i}") for i in range(n)]


async def test_the_idle_query_finds_quiet_sessions_with_enough_unsummarised_messages(client, db_session) -> None:
    import datetime as dt

    quiet, companion = await ids(client)
    busy, _ = await ids(client)
    short, _ = await ids(client)
    done, _ = await ids(client)
    await fill(db_session, quiet, 6)
    await fill(db_session, short, 2)
    covered = await fill(db_session, done, 6)
    await fill(db_session, busy, 6)
    await SessionSummaryRepository(db_session, CIPHER).upsert(
        session_id=done, companion_id=companion, summary="s", covers_from=covered[0].created_at,
        covers_to=covered[-1].created_at, message_count=6,
    )
    for sid in (quiet, short, done):
        await age(db_session, sid, 120)
    repo = SessionSummaryRepository(db_session, CIPHER)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)

    found = await repo.list_idle_unsummarized(companion, idle_before=cutoff, exclude=None, min_messages=4, limit=10)

    assert found == [quiet], "busy: not idle; short: too few; done: already summarised"
    assert await repo.list_idle_unsummarized(companion, idle_before=cutoff, exclude=quiet, min_messages=4, limit=10) == []


async def test_a_session_with_new_messages_after_its_summary_is_found_again(client, db_session) -> None:
    import datetime as dt

    sid, companion = await ids(client)
    first = await fill(db_session, sid, 5)
    repo = SessionSummaryRepository(db_session, CIPHER)
    await repo.upsert(session_id=sid, companion_id=companion, summary="s", covers_from=first[0].created_at,
                      covers_to=first[-1].created_at, message_count=5)
    await fill(db_session, sid, 4)
    await age(db_session, sid, 90)

    found = await repo.list_idle_unsummarized(
        companion, idle_before=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30),
        exclude=None, min_messages=4, limit=5,
    )
    assert found == [sid]


async def test_the_close_endpoint_returns_202_and_starts_the_close(app, client, db_session) -> None:
    spy = SpySummarizer()
    app.dependency_overrides[get_session_summarizer] = lambda: spy
    sid, _ = await ids(client)

    response = await client.post(f"/api/sessions/{sid}/close", headers=csrf(client))
    await __import__("asyncio").sleep(0.05)

    assert response.status_code == 202 and spy.closed == [sid]


async def test_closing_needs_the_csrf_header(client) -> None:
    sid, _ = await ids(client)
    assert (await client.post(f"/api/sessions/{sid}/close")).status_code == 403


async def test_closing_someone_elses_or_a_missing_session_is_404(app, client) -> None:
    sid, _ = await ids(client)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bob:
        await bob.post("/api/auth/register", json={"email": "bob@example.com", "password": PASSWORD})
        assert (await bob.post(f"/api/sessions/{sid}/close", headers=csrf(bob))).status_code == 404
        assert (await bob.post(f"/api/sessions/{uuid.uuid4()}/close", headers=csrf(bob))).status_code == 404


async def test_closing_requires_a_login(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.post(f"/api/sessions/{uuid.uuid4()}/close")).status_code in (401, 403)


# --- recalling earlier sessions (S2.2.2) --------------------------------------------


async def summarise(db: AsyncSession, session_id: uuid.UUID, companion_id: uuid.UUID, text_: str) -> None:
    msgs = await fill(db, session_id, 4)
    await SessionSummaryRepository(db, CIPHER).upsert(
        session_id=session_id, companion_id=companion_id, summary=text_,
        covers_from=msgs[0].created_at, covers_to=msgs[-1].created_at, message_count=4,
    )


async def test_recent_summaries_are_scoped_to_the_companion_ordered_and_exclude_the_current(client, db_session) -> None:
    first, companion = await ids(client)
    second, _ = await ids(client)
    current, _ = await ids(client)
    await summarise(db_session, first, companion, "older chat")
    await summarise(db_session, second, companion, "newer chat")
    await summarise(db_session, current, companion, "this chat")
    repo = SessionSummaryRepository(db_session, CIPHER)

    found = await repo.list_recent_for_companion(companion, exclude=current, limit=5)

    assert [r.summary for r in found] == ["newer chat", "older chat"]
    assert await repo.list_recent_for_companion(uuid.uuid4(), exclude=None, limit=5) == []
    assert len(await repo.list_recent_for_companion(companion, exclude=None, limit=1)) == 1


async def test_a_new_session_is_told_about_the_earlier_one_and_never_about_another_users(app, client, db_session, chat) -> None:
    earlier, companion = await ids(client)
    await summarise(db_session, earlier, companion, "They adopted a greyhound named Comet.")
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bob:
        await bob.post("/api/auth/register", json={"email": "bob@example.com", "password": PASSWORD})
        bob_session, bob_companion = await ids(bob)
        await summarise(db_session, bob_session, bob_companion, "Bob's private secret.")

        fresh, _ = await ids(client)
        await client.post("/api/chat/stream", json={"session_id": str(fresh), "messages": [{"role": "user", "content": "hi"}]},
                          headers=csrf(client))
        mine = chat.calls[-1][1]
        bob_fresh, _ = await ids(bob)
        await bob.post("/api/chat/stream", json={"session_id": str(bob_fresh), "messages": [{"role": "user", "content": "hi"}]},
                       headers=csrf(bob))
        theirs = chat.calls[-1][1]

    assert mine is not None and "Comet" in compose_system_prompt(mine) and "Bob" not in compose_system_prompt(mine)
    assert theirs is not None and "private secret" in compose_system_prompt(theirs) and "Comet" not in compose_system_prompt(theirs)
