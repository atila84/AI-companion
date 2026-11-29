"""Integration tests for fact history and corrections (S2.1.2) on real Postgres."""

import json
import os
import uuid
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
from src.utils.background import wait_for_background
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
        yield StreamChunk(type=StreamChunkType.TOKEN, content="Noted!")
        yield StreamChunk(type=StreamChunkType.DONE)

    async def stream_response(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[str]:
        from src.utils.sse import format_sse

        async for chunk in self.stream_chunks(request, persona):
            yield format_sse(chunk)


class SequenceProvider(CompanionModelProvider):
    def __init__(self, *replies: str) -> None:
        self.replies, self.prompts = list(replies), []

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        self.prompts.append(messages[0].content)
        yield self.replies.pop(0)


class FixedResolver:
    def __init__(self, provider: SequenceProvider) -> None:
        self.provider = provider

    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        return self.provider, ProviderConfig(model="m"), False


def fact(key: str, value: str, action: str = "add", target: int | None = None) -> dict[str, object]:
    return {"action": action, "target": target, "category": "preference", "key": key, "value": value, "confidence": 0.9}


def reply(*facts: dict[str, object]) -> str:
    return json.dumps({"facts": list(facts)})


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


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await http.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def companion(client: httpx.AsyncClient) -> uuid.UUID:
    return uuid.UUID((await client.get("/api/companions")).json()[0]["id"])


def script(app, db_session: AsyncSession, *replies: str) -> SequenceProvider:
    provider = SequenceProvider(*replies)

    @asynccontextmanager
    async def scope() -> AsyncIterator[MemoryUnitOfWork]:
        yield MemoryUnitOfWork(db_session, MemoryRepository(db_session, CIPHER))

    extractor = MemoryExtractor(FixedResolver(provider), scope, model_id=None, timeout_seconds=5)  # type: ignore[arg-type]
    app.dependency_overrides[get_memory_extractor] = lambda: extractor
    return provider


async def say(client: httpx.AsyncClient, sid: str, content: str) -> None:
    response = await client.post(
        "/api/chat/stream",
        json={"session_id": sid, "messages": [{"role": "user", "content": content}]},
        headers=csrf(client),
    )
    assert response.status_code == 200
    await wait_for_background()


async def repo(db_session: AsyncSession) -> MemoryRepository:
    return MemoryRepository(db_session, CIPHER)


# --- the acceptance criterion through the whole stack ---------------------------------------------------


async def test_a_correction_in_chat_leaves_one_live_fact_with_the_old_value_in_history(app, client, db_session) -> None:
    """"my favourite colour is blue" then "actually it's green": one fact, green, blue in history."""
    script(app, db_session, reply(fact("favourite_colour", "blue")), reply(fact("favourite_colour", "green", "update", 1)))
    sid = (await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"]

    await say(client, sid, "My favourite colour is blue, by the way")
    await say(client, sid, "Actually, my favourite colour is green now")

    facts = await (await repo(db_session)).list_current(await companion(client))
    assert [(f.key, f.value) for f in facts] == [("favourite_colour", "green")]
    history = await (await repo(db_session)).history_of(facts[0].id)
    assert [(h.value, h.superseded_by) for h in history] == [("blue", facts[0].id)]


async def test_the_model_is_shown_what_the_companion_already_knows(app, client, db_session) -> None:
    provider = script(app, db_session, reply(fact("pet_name", "Rex")), reply())
    sid = (await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"]

    await say(client, sid, "My dog is called Rex and he is lovely")
    await say(client, sid, "He turns three next week actually")

    assert "(none yet)" in provider.prompts[0]
    assert "[1] pet_name: Rex" in provider.prompts[1]


# --- history in the repository ----------------------------------------------------------------------------


async def add(db_session: AsyncSession, cid: uuid.UUID, key: str, value: str, **extra: object):  # noqa: ANN201
    return await (await repo(db_session)).add(
        companion_id=cid, category="preference", key=key, value=value, confidence=0.9, source_message_id=None, **extra  # type: ignore[arg-type]
    )


async def test_a_superseded_fact_leaves_the_live_list_but_keeps_its_value(app, client, db_session) -> None:
    cid, r = await companion(client), await repo(db_session)
    blue = await add(db_session, cid, "favourite_colour", "blue")
    green = await add(db_session, cid, "favourite_colour", "green")

    await r.supersede(blue.id, green.id)

    assert [f.value for f in await r.list_current(cid)] == ["green"]
    assert [h.value for h in await r.history_of(green.id)] == ["blue"]


async def test_history_runs_back_through_every_correction_newest_first(app, client, db_session) -> None:
    cid, r = await companion(client), await repo(db_session)
    versions = [await add(db_session, cid, "favourite_colour", v) for v in ("blue", "green", "red")]
    await r.supersede(versions[0].id, versions[1].id)
    await r.supersede(versions[1].id, versions[2].id)

    history = await r.history_of(versions[2].id)

    assert [h.value for h in history] == ["green", "blue"]
    assert await r.history_of(versions[0].id) == [], "the oldest version has no earlier value"


async def test_history_is_stored_encrypted_like_everything_else(app, client, db_session) -> None:
    cid, r = await companion(client), await repo(db_session)
    old, new = await add(db_session, cid, "secret_thing", "the old secret"), await add(db_session, cid, "secret_thing", "the new secret")
    await r.supersede(old.id, new.id)

    raw = (await db_session.execute(text("SELECT value_ciphertext FROM memory_facts"))).scalars().all()

    assert len(raw) == 2 and not any("secret" in c for c in raw)


async def test_deleting_a_fact_deletes_all_its_earlier_versions(app, client, db_session) -> None:
    cid, r = await companion(client), await repo(db_session)
    a, b, c = [await add(db_session, cid, "pet_name", v) for v in ("Rex", "Max", "Bo")]
    other = await add(db_session, cid, "city", "Berlin")
    await r.supersede(a.id, b.id)
    await r.supersede(b.id, c.id)

    removed = await r.delete_with_history(c.id)

    assert removed == 3
    assert [f.value for f in await r.list_current(cid)] == ["Berlin"], "only the unrelated fact remains"
    assert other


async def test_deleting_only_the_newest_row_would_resurrect_the_old_value(app, client, db_session) -> None:
    """Why `delete_with_history` exists. The foreign key sets `superseded_by` to NULL when its target
    goes away, so a plain delete turns the old version back into a live fact. If this ever stops
    being true, the extra deletion work could be simplified."""
    cid, r = await companion(client), await repo(db_session)
    old, new = await add(db_session, cid, "pet_name", "Rex"), await add(db_session, cid, "pet_name", "Max")
    await r.supersede(old.id, new.id)

    await db_session.execute(text("DELETE FROM memory_facts WHERE id = :id"), {"id": new.id})

    assert [f.value for f in await r.list_current(cid)] == ["Rex"]


async def test_pinned_can_be_set_on_creation(app, client, db_session) -> None:
    cid = await companion(client)

    pinned = await add(db_session, cid, "name", "Ada", pinned=True)

    assert pinned.pinned is True and (await add(db_session, cid, "city", "Leeds")).pinned is False
