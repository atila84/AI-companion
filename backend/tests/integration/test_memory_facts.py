"""Integration tests for stored facts and the chat-to-memory flow (S2.1.1), on real Postgres."""

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_chat_service, get_memory_extractor
from src.db import get_session
from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.personas.base import PersonaConfig
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository, MemoryUnitOfWork
from src.services.memory_extraction import MemoryExtractor
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from tests.conftest import TEST_ENCRYPTION_KEY

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


class FakeChat:
    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False

    def is_crisis(self, *args: object, **kwargs: object) -> bool:
        return False

    def generation_kind(self, *args: object, **kwargs: object) -> str:
        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(type=StreamChunkType.TOKEN, content="Rex is a lovely name!")
        yield StreamChunk(type=StreamChunkType.DONE)

    async def stream_response(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[str]:
        from src.utils.sse import format_sse

        async for chunk in self.stream_chunks(request, persona):
            yield format_sse(chunk)


class ScriptedProvider(CompanionModelProvider):
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        if isinstance(self.reply, Exception):
            raise self.reply
        yield self.reply


class ScriptedResolver:
    def __init__(self, provider: ScriptedProvider) -> None:
        self.provider = provider

    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        return self.provider, ProviderConfig(model="m"), False


REPLY = json.dumps({"facts": [
    {"category": "relationship", "key": "pet_name", "value": "Rex", "confidence": 0.95},
    {"category": "identity", "key": "city", "value": "Berlin", "confidence": 0.9},
]})


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.memory_facts')"))).scalar():
        pytest.skip("memory_facts table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_chat_service] = lambda: FakeChat()
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_chat_service, get_memory_extractor):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


def use_extractor(app, db_session: AsyncSession, reply: str | Exception) -> None:
    """Real `MemoryExtractor` and real storage; only the model is scripted.

    The unit of work uses the test's own session, so the rows are rolled back
    with everything else instead of being committed to the dev database.
    """

    @asynccontextmanager
    async def scope() -> AsyncIterator[MemoryUnitOfWork]:
        yield MemoryUnitOfWork(db_session, MemoryRepository(db_session, CIPHER))

    extractor = MemoryExtractor(ScriptedResolver(ScriptedProvider(reply)), scope, model_id=None, timeout_seconds=5)  # type: ignore[arg-type]
    app.dependency_overrides[get_memory_extractor] = lambda: extractor


def make_client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")  # type: ignore[arg-type]


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as http:
        await http.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def say(client: httpx.AsyncClient, session_id: str, content: str) -> httpx.Response:
    return await client.post(
        "/api/chat/stream",
        json={"session_id": session_id, "messages": [{"role": "user", "content": content}]},
        headers=csrf(client),
    )


async def new_session(client: httpx.AsyncClient) -> str:
    return (await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"]


async def companion_id(client: httpx.AsyncClient) -> str:
    return (await client.get("/api/companions")).json()[0]["id"]


async def stored_facts(db_session: AsyncSession, cid: str) -> list:
    import uuid

    return await MemoryRepository(db_session, CIPHER).list_current(uuid.UUID(cid))


# --- the flow ---------------------------------------------------------------------------------


async def test_facts_from_a_chat_are_stored_against_the_companion(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)

    response = await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    assert response.status_code == 200 and '"type":"done"' in response.text
    facts = await stored_facts(db_session, await companion_id(client))
    assert {(f.key, f.value) for f in facts} == {("pet_name", "Rex"), ("city", "Berlin")}


async def test_each_fact_points_back_to_the_message_it_came_from(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    source = (await stored_facts(db_session, await companion_id(client)))[0].source_message_id
    user_message_id = (await client.get(f"/api/sessions/{sid}/messages")).json()[0]["id"]

    assert str(source) == user_message_id


async def test_saying_it_again_does_not_duplicate_facts(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    for _ in range(2):
        await say(client, sid, "My dog is named Rex and I live in Berlin")
        await wait_for_background()

    assert len(await stored_facts(db_session, await companion_id(client))) == 2


async def test_facts_belong_to_the_companion_and_span_sessions(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    first, second = await new_session(client), await new_session(client)
    await say(client, first, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    facts_after_first = await stored_facts(db_session, await companion_id(client))
    await client.delete(f"/api/sessions/{first}", headers=csrf(client))

    assert len(facts_after_first) == 2
    assert len(await stored_facts(db_session, await companion_id(client))) == 2, "deleting a chat keeps what was learned"
    assert second


async def test_deleting_the_source_chat_keeps_the_fact_but_clears_its_source(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    await client.delete(f"/api/sessions/{sid}", headers=csrf(client))

    facts = await stored_facts(db_session, await companion_id(client))
    assert len(facts) == 2 and all(f.source_message_id is None for f in facts)


# --- encryption at rest ---------------------------------------------------------------------------


async def test_fact_keys_and_values_are_ciphertext_in_the_database(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    raw = (await db_session.execute(text("SELECT key_ciphertext, value_ciphertext FROM memory_facts"))).all()
    dump = " ".join(c for row in raw for c in row)

    assert raw and "Rex" not in dump and "Berlin" not in dump and "pet_name" not in dump
    assert all(c.startswith("gAAAA") for row in raw for c in row)


# --- the acceptance criterion: failure never affects the reply ----------------------------------------


async def test_a_failing_extraction_leaves_the_conversation_intact(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, RuntimeError("model exploded"))
    sid = await new_session(client)

    response = await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    assert response.status_code == 200 and "lovely name" in response.text and '"type":"done"' in response.text
    history = (await client.get(f"/api/sessions/{sid}/messages")).json()
    assert [m["role"] for m in history] == ["user", "assistant"], "both sides saved"
    assert await stored_facts(db_session, await companion_id(client)) == []


async def test_garbage_from_the_model_stores_nothing_and_changes_nothing(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, "I'm sorry, but I cannot help with that request.")
    sid = await new_session(client)

    response = await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    assert response.status_code == 200
    assert await stored_facts(db_session, await companion_id(client)) == []


async def test_extraction_is_off_without_an_extractor(app, client, db_session) -> None:
    """The test environment disables it; nothing may call a model or write facts."""
    sid = await new_session(client)

    await say(client, sid, "My dog is named Rex and I live in Berlin")

    assert (await db_session.execute(text("SELECT count(*) FROM memory_facts"))).scalar() == 0


async def test_unsaved_chat_never_learns_anything(app, client, db_session) -> None:
    use_extractor(app, db_session, REPLY)

    response = await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "My dog is named Rex"}]})

    assert response.status_code == 200
    assert (await db_session.execute(text("SELECT count(*) FROM memory_facts"))).scalar() == 0


# --- repository ------------------------------------------------------------------------------------------


async def test_deleting_a_companion_deletes_its_facts(app, client, db_session) -> None:
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    await db_session.execute(text("DELETE FROM users"))

    assert (await db_session.execute(text("SELECT count(*) FROM memory_facts"))).scalar() == 0


async def test_a_wrong_key_cannot_read_facts(app, client, db_session) -> None:
    from cryptography.fernet import Fernet

    from src.repositories.encryption import DecryptionError
    import uuid
    from src.utils.background import wait_for_background

    use_extractor(app, db_session, REPLY)
    sid = await new_session(client)
    await say(client, sid, "My dog is named Rex and I live in Berlin")
    await wait_for_background()

    with pytest.raises(DecryptionError):
        await MemoryRepository(db_session, FernetCipher([Fernet.generate_key().decode()])).list_current(
            uuid.UUID(await companion_id(client))
        )
