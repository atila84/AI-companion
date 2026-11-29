"""Integration tests for the memory management API (F2.3) on real Postgres."""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_memory_extractor, get_session_summarizer
from src.db import get_session
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository
from src.repositories.message_repository import MessageRepository
from tests.conftest import TEST_ENCRYPTION_KEY

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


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
    app.dependency_overrides[get_memory_extractor] = lambda: None
    app.dependency_overrides[get_session_summarizer] = lambda: None
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_memory_extractor, get_session_summarizer):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


async def signed_in(app, email: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    return client


@pytest.fixture
async def ada(app) -> AsyncIterator[httpx.AsyncClient]:
    client = await signed_in(app, "ada@example.com")
    yield client
    await client.aclose()


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def companion_of(client: httpx.AsyncClient) -> uuid.UUID:
    return uuid.UUID((await client.get("/api/companions")).json()[0]["id"])


async def remember(db: AsyncSession, companion: uuid.UUID, key: str, value: str, *, source: uuid.UUID | None = None,
                   pinned: bool = False, category: str = "other"):
    return await MemoryRepository(db, CIPHER).add(
        companion_id=companion, category=category, key=key, value=value,  # type: ignore[arg-type]
        confidence=0.9, source_message_id=source, pinned=pinned,
    )


# --- S2.3.1: see everything ---------------------------------------------------------


async def test_the_memory_list_requires_a_login(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/memory/facts")).status_code == 401


async def test_a_new_companion_remembers_nothing(ada) -> None:
    response = await ada.get("/api/memory/facts")
    assert response.status_code == 200 and response.json() == []


async def test_the_list_shows_decrypted_facts_pinned_first_with_their_source_chat(ada, db_session) -> None:
    companion = await companion_of(ada)
    session = (await ada.post("/api/sessions", json={"title": "Dog talk"}, headers=csrf(ada))).json()["id"]
    message = await MessageRepository(db_session, CIPHER).add(session_id=uuid.UUID(session), role="user", content="Rex!")
    await remember(db_session, companion, "city", "Berlin", category="identity")
    await remember(db_session, companion, "pet_name", "Rex", source=message.id, category="relationship")
    await remember(db_session, companion, "likes", "tea", pinned=True, category="preference")

    facts = (await ada.get("/api/memory/facts")).json()

    assert [f["key"] for f in facts][0] == "likes", "pinned first"
    by_key = {f["key"]: f for f in facts}
    assert by_key["pet_name"]["value"] == "Rex" and by_key["pet_name"]["category"] == "relationship"
    assert by_key["pet_name"]["source"] == {"id": session, "title": "Dog talk"}
    assert by_key["city"]["source"] is None
    assert set(by_key["city"]) == {"id", "category", "key", "value", "pinned", "user_edited", "source", "updated_at"}


async def test_superseded_facts_are_not_listed(ada, db_session) -> None:
    companion = await companion_of(ada)
    old = await remember(db_session, companion, "favourite_colour", "blue")
    repo = MemoryRepository(db_session, CIPHER)
    new = await repo.add(companion_id=companion, category="preference", key="favourite_colour", value="green",
                         confidence=0.9, source_message_id=None)
    await repo.supersede(old.id, new.id)

    assert [f["value"] for f in (await ada.get("/api/memory/facts")).json()] == ["green"]


async def test_one_user_never_sees_anothers_memory(app, ada, db_session) -> None:
    await remember(db_session, await companion_of(ada), "secret", "ada-only")
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await bob.get("/api/memory/facts")).json() == []
    finally:
        await bob.aclose()
