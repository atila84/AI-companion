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

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None) -> AsyncIterator[StreamChunk]:
        self.calls.append((request, persona))
        yield StreamChunk(type=StreamChunkType.TOKEN, content="ok")
        yield StreamChunk(type=StreamChunkType.DONE)

    async def stream_response(self, request: ChatRequest, persona: PersonaConfig | None = None) -> AsyncIterator[str]:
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
