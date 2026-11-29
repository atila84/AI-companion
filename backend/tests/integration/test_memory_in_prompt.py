"""Integration tests: stored facts reach the model's prompt (S2.1.3), on real Postgres.

Only the chat engine is fake (it records the persona it was given); the
request, session, encryption and fact queries are real.
"""

import os
import time
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_chat_service, get_memory_extractor
from src.db import get_session
from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.personas.base import BASE_SYSTEM_INSTRUCTIONS, PersonaConfig, compose_system_prompt
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository
from src.services.memory_assembly import assemble_memory_block, estimate_tokens
from tests.conftest import TEST_ENCRYPTION_KEY

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


class RecordingChat:
    def __init__(self) -> None:
        self.personas: list[PersonaConfig | None] = []

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        self.personas.append(persona)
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

    if not (await db_session.execute(text("SELECT to_regclass('public.memory_facts')"))).scalar():
        pytest.skip("memory_facts table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_chat_service] = lambda: chat
    app.dependency_overrides[get_memory_extractor] = lambda: None
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_chat_service, get_memory_extractor):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await http.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def say(client: httpx.AsyncClient, text_: str = "hello") -> httpx.Response:
    session_id = (await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"]
    return await client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "messages": [{"role": "user", "content": text_}]},
        headers=csrf(client),
    )


async def remember(client: httpx.AsyncClient, db: AsyncSession, key: str, value: str, **kw: object) -> uuid.UUID:
    companion = uuid.UUID((await client.get("/api/companions")).json()[0]["id"])
    await MemoryRepository(db, CIPHER).add(
        companion_id=companion, category="other", key=key, value=value, confidence=0.9, source_message_id=None, **kw  # type: ignore[arg-type]
    )
    return companion


async def test_a_stored_fact_reaches_the_prompt_of_the_next_reply(client, db_session, chat) -> None:
    await remember(client, db_session, "pet_name", "Biscuit")

    await say(client, "who am I?")

    persona = chat.personas[-1]
    assert persona is not None and persona.memory_block is not None
    prompt = compose_system_prompt(persona)
    assert prompt.startswith(BASE_SYSTEM_INSTRUCTIONS) and "- pet name: Biscuit" in prompt


async def test_a_companion_with_no_facts_gets_the_unchanged_prompt(client, chat) -> None:
    await say(client)
    persona = chat.personas[-1]
    assert persona is not None and compose_system_prompt(persona) == BASE_SYSTEM_INSTRUCTIONS


async def test_a_superseded_fact_is_not_injected(client, db_session, chat) -> None:
    companion = await remember(client, db_session, "favourite_colour", "blue")
    repo = MemoryRepository(db_session, CIPHER)
    old = (await repo.list_current(companion))[0]
    new = await repo.add(companion_id=companion, category="preference", key="favourite_colour", value="green", confidence=0.9, source_message_id=None)
    await repo.supersede(old.id, new.id)

    await say(client)

    block = chat.personas[-1].memory_block or ""  # type: ignore[union-attr]
    assert "green" in block and "blue" not in block


async def test_another_users_facts_never_appear(app, client, db_session, chat) -> None:
    await remember(client, db_session, "secret", "ada-only")
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bob:
        await bob.post("/api/auth/register", json={"email": "bob@example.com", "password": PASSWORD})
        await say(bob)

    persona = chat.personas[-1]
    assert persona is not None and persona.memory_block is None


async def test_many_facts_stay_under_budget_and_read_fast(client, db_session) -> None:
    """AC: budget holds regardless of count, and read + decrypt + assemble stays under 150ms."""
    companion = await remember(client, db_session, "seed", "x")
    repo = MemoryRepository(db_session, CIPHER)
    for i in range(500):
        await repo.add(companion_id=companion, category="other", key=f"fact_{i}", value="a detail " * 8, confidence=0.9, source_message_id=None)

    samples: list[float] = []
    for _ in range(20):
        start = time.perf_counter()
        block = assemble_memory_block(await repo.list_current(companion), 400)
        samples.append(time.perf_counter() - start)

    assert block is not None and estimate_tokens(block) <= 400
    # p90 of 20, not the single slowest: the AC is a p95 bound, and one scheduler stall must not fail CI.
    assert sorted(samples)[-2] < 0.15, f"p90 of 20: {sorted(samples)[-2]:.3f}s (all: {sorted(samples)[-3:]})"
