"""Integration tests for `/api/sessions` (S1.3.2), on real Postgres rolled back per test."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter
from src.db import get_session

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.chat_sessions')"))).scalar():
        pytest.skip("chat_sessions table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    _auth_rate_limiter.cache_clear()
    yield app
    app.dependency_overrides.pop(get_session, None)
    _auth_rate_limiter.cache_clear()


def make_client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")  # type: ignore[arg-type]


@asynccontextmanager
async def signed_in_client(app, email: str) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as client:
        await client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        yield client


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with signed_in_client(app, "ada@example.com") as http:
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def create(client: httpx.AsyncClient, title: str | None = None) -> dict:
    body = {} if title is None else {"title": title}
    response = await client.post("/api/sessions", json=body, headers=csrf(client))
    assert response.status_code == 201, response.text
    return response.json()


async def test_requires_a_session(app) -> None:
    async with make_client(app) as anonymous:
        assert (await anonymous.get("/api/sessions")).status_code == 401
        assert (await anonymous.post("/api/sessions", json={})).status_code in (401, 403)


async def test_a_new_user_has_no_sessions(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/sessions")).json() == []


async def test_create_returns_the_session_tied_to_the_users_companion(client: httpx.AsyncClient) -> None:
    companion = (await client.get("/api/companions")).json()[0]

    session = await create(client, "Beach scene")

    assert session["title"] == "Beach scene"
    assert session["companion_id"] == companion["id"]


async def test_create_without_a_title_uses_the_default(client: httpx.AsyncClient) -> None:
    assert (await create(client))["title"] == "New chat"


async def test_create_makes_the_default_companion_if_there_is_none_yet(client: httpx.AsyncClient) -> None:
    """A user may create a thread before ever listing companions."""
    session = await create(client)

    companions = (await client.get("/api/companions")).json()
    assert len(companions) == 1 and companions[0]["id"] == session["companion_id"]


async def test_multiple_sessions_with_one_companion_listed_most_recent_first(client: httpx.AsyncClient) -> None:
    first, second, third = await create(client, "main"), await create(client, "scenario"), await create(client, "another")

    listed = (await client.get("/api/sessions")).json()

    assert [s["id"] for s in listed] == [third["id"], second["id"], first["id"]]
    assert len({s["companion_id"] for s in listed}) == 1


async def test_pagination(client: httpx.AsyncClient) -> None:
    for i in range(3):
        await create(client, f"s{i}")

    page = (await client.get("/api/sessions", params={"limit": 2, "offset": 1})).json()

    assert [s["title"] for s in page] == ["s1", "s0"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
async def test_pagination_bounds_are_enforced(client: httpx.AsyncClient, params: dict[str, int]) -> None:
    assert (await client.get("/api/sessions", params=params)).status_code == 422


async def test_rename(client: httpx.AsyncClient) -> None:
    session = await create(client, "old")

    response = await client.patch(f"/api/sessions/{session['id']}", json={"title": "  new name "}, headers=csrf(client))

    assert response.status_code == 200 and response.json()["title"] == "new name"
    assert (await client.get("/api/sessions")).json()[0]["title"] == "new name"


@pytest.mark.parametrize("title", ["", "   ", "x" * 121])
async def test_rename_rejects_bad_titles(client: httpx.AsyncClient, title: str) -> None:
    session = await create(client)

    response = await client.patch(f"/api/sessions/{session['id']}", json={"title": title}, headers=csrf(client))

    assert response.status_code == 422


async def test_delete(client: httpx.AsyncClient) -> None:
    keep, doomed = await create(client, "keep"), await create(client, "doomed")

    response = await client.delete(f"/api/sessions/{doomed['id']}", headers=csrf(client))

    assert response.status_code == 204
    assert [s["id"] for s in (await client.get("/api/sessions")).json()] == [keep["id"]]


async def test_deleting_twice_is_a_404(client: httpx.AsyncClient) -> None:
    session = await create(client)
    await client.delete(f"/api/sessions/{session['id']}", headers=csrf(client))

    assert (await client.delete(f"/api/sessions/{session['id']}", headers=csrf(client))).status_code == 404


async def test_mutations_require_csrf(client: httpx.AsyncClient) -> None:
    session = await create(client)

    assert (await client.post("/api/sessions", json={})).status_code == 403
    assert (await client.patch(f"/api/sessions/{session['id']}", json={"title": "x"})).status_code == 403
    assert (await client.delete(f"/api/sessions/{session['id']}")).status_code == 403
    assert len((await client.get("/api/sessions")).json()) == 1, "nothing changed"


# --- ownership --------------------------------------------------------------------


async def test_users_only_see_their_own_sessions(app, client: httpx.AsyncClient) -> None:
    await create(client, "Ada's")
    async with signed_in_client(app, "eve@example.com") as eve:
        await create(eve, "Eve's")

        assert [s["title"] for s in (await eve.get("/api/sessions")).json()] == ["Eve's"]
    assert [s["title"] for s in (await client.get("/api/sessions")).json()] == ["Ada's"]


async def test_cannot_rename_or_delete_another_users_session(app, client: httpx.AsyncClient) -> None:
    """404, not 403: a distinct error would reveal which ids exist."""
    mine = await create(client, "mine")
    async with signed_in_client(app, "eve@example.com") as eve:
        renamed = await eve.patch(f"/api/sessions/{mine['id']}", json={"title": "pwned"}, headers=csrf(eve))
        deleted = await eve.delete(f"/api/sessions/{mine['id']}", headers=csrf(eve))

    assert renamed.status_code == 404 and deleted.status_code == 404
    assert [s["title"] for s in (await client.get("/api/sessions")).json()] == ["mine"], "untouched"


async def test_unknown_id_is_the_same_404_as_someone_elses(client: httpx.AsyncClient) -> None:
    unknown = "00000000-0000-0000-0000-000000000000"

    assert (await client.patch(f"/api/sessions/{unknown}", json={"title": "x"}, headers=csrf(client))).status_code == 404
    assert (await client.delete(f"/api/sessions/{unknown}", headers=csrf(client))).status_code == 404


async def test_deleting_a_user_cascades_to_their_sessions(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    await create(client)

    await db_session.execute(text("DELETE FROM users"))

    assert (await db_session.execute(text("SELECT count(*) FROM chat_sessions"))).scalar() == 0
