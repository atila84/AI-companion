"""Integration tests for login, refresh, logout and /me (S1.2.3).

Real Postgres (rolled back after each test) and real cookies: httpx's cookie
jar honours `Path`, `Expires` and deletion, so these exercise what a browser would.
"""

import os
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter
from src.db import get_session

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"
EMAIL = "ada@example.com"


def make_client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")  # type: ignore[arg-type]


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    _auth_rate_limiter.cache_clear()
    yield app
    app.dependency_overrides.pop(get_session, None)
    _auth_rate_limiter.cache_clear()


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as http:
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def signed_in(client: httpx.AsyncClient) -> httpx.Response:
    await client.post("/api/auth/register", json={"email": EMAIL, "password": PASSWORD})
    client.cookies.clear()
    return await client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})


# --- login ---------------------------------------------------------------


async def test_login_sets_the_three_cookies_with_the_right_flags(client: httpx.AsyncClient) -> None:
    response = await signed_in(client)

    assert response.status_code == 200
    raw = {c.split("=")[0]: c for c in response.headers.get_list("set-cookie")}
    assert set(raw) == {"access_token", "refresh_token", "csrf_token"}
    assert "HttpOnly" in raw["access_token"] and "HttpOnly" in raw["refresh_token"]
    assert "HttpOnly" not in raw["csrf_token"], "JS must be able to read the CSRF token"
    assert "Path=/api/auth" in raw["refresh_token"], "refresh token must not travel with ordinary requests"
    assert all("SameSite=lax" in c for c in raw.values())
    assert all("expires=" in c.lower() for c in raw.values()), "must outlive the browser session"


async def test_login_rejects_wrong_password_and_unknown_email_identically(client: httpx.AsyncClient) -> None:
    await client.post("/api/auth/register", json={"email": EMAIL, "password": PASSWORD})
    client.cookies.clear()

    wrong = await client.post("/api/auth/login", json={"email": EMAIL, "password": "wrong password!!"})
    unknown = await client.post("/api/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert not wrong.headers.get_list("set-cookie")


async def test_login_response_never_contains_tokens_or_password(client: httpx.AsyncClient) -> None:
    response = await signed_in(client)

    assert set(response.json()) == {"id", "email", "tier", "created_at", "has_password", "email_verified"}
    assert client.cookies.get("access_token") not in response.text


async def test_register_also_signs_the_user_in(client: httpx.AsyncClient) -> None:
    await client.post("/api/auth/register", json={"email": EMAIL, "password": PASSWORD})

    me = await client.get("/api/auth/me")

    assert me.status_code == 200 and me.json()["email"] == EMAIL


# --- /me -----------------------------------------------------------------


async def test_me_requires_a_session(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_me_returns_the_signed_in_user(client: httpx.AsyncClient) -> None:
    await signed_in(client)

    response = await client.get("/api/auth/me")

    assert response.status_code == 200 and response.json()["email"] == EMAIL


async def test_a_garbage_access_cookie_is_rejected(client: httpx.AsyncClient) -> None:
    client.cookies.set("access_token", "garbage")

    assert (await client.get("/api/auth/me")).status_code == 401


async def test_an_expired_access_token_is_rejected(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    await signed_in(client)
    await db_session.execute(text("UPDATE auth_sessions SET access_expires_at = now() - interval '1 second'"))

    assert (await client.get("/api/auth/me")).status_code == 401


# --- persistence ---------------------------------------------------------


async def test_session_survives_a_fresh_client_and_app_state(app, client: httpx.AsyncClient) -> None:
    """The AC "tokens survive restart": state lives in Postgres, not in process memory.

    A second client given only the cookie *values* stands in for a restarted
    browser against a restarted server.
    """
    await signed_in(client)
    saved = {name: client.cookies.get(name) for name in ("access_token", "refresh_token", "csrf_token")}
    _auth_rate_limiter.cache_clear()
    from src.api.deps import get_password_hasher

    get_password_hasher.cache_clear()

    async with make_client(app) as reborn:
        for name, value in saved.items():
            reborn.cookies.set(name, value, path="/api/auth" if name == "refresh_token" else "/")
        me = await reborn.get("/api/auth/me")
        refreshed = await reborn.post("/api/auth/refresh", headers=csrf(reborn))

    assert me.status_code == 200
    assert refreshed.status_code == 204


# --- refresh -------------------------------------------------------------


async def test_refresh_rotates_the_cookies(client: httpx.AsyncClient) -> None:
    await signed_in(client)
    before = {n: client.cookies.get(n) for n in ("access_token", "refresh_token")}

    response = await client.post("/api/auth/refresh", headers=csrf(client))

    assert response.status_code == 204
    assert client.cookies.get("access_token") != before["access_token"]
    assert client.cookies.get("refresh_token") != before["refresh_token"]
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_refresh_without_csrf_header_is_forbidden(client: httpx.AsyncClient) -> None:
    await signed_in(client)

    assert (await client.post("/api/auth/refresh")).status_code == 403
    assert (await client.post("/api/auth/refresh", headers={"X-CSRF-Token": "wrong"})).status_code == 403


async def test_refresh_without_a_session_clears_cookies_and_returns_401(client: httpx.AsyncClient) -> None:
    client.cookies.set("csrf_token", "x")

    response = await client.post("/api/auth/refresh", headers={"X-CSRF-Token": "x"})

    assert response.status_code == 401
    assert len(response.headers.get_list("set-cookie")) == 3, "all three cookies must be expired"


async def test_replaying_a_stolen_refresh_token_kills_the_session(app, client: httpx.AsyncClient) -> None:
    await signed_in(client)
    stolen = client.cookies.get("refresh_token")
    await client.post("/api/auth/refresh", headers=csrf(client))  # legitimate user rotates
    assert (await client.get("/api/auth/me")).status_code == 200

    async with make_client(app) as attacker:
        attacker.cookies.set("refresh_token", stolen, path="/api/auth")
        attacker.cookies.set("csrf_token", "x")
        replay = await attacker.post("/api/auth/refresh", headers={"X-CSRF-Token": "x"})

    assert replay.status_code == 401
    assert (await client.get("/api/auth/me")).status_code == 401, "the real user is signed out too"


# --- logout --------------------------------------------------------------


async def test_logout_invalidates_the_session_server_side(app, client: httpx.AsyncClient) -> None:
    """The AC "logout genuinely invalidates server-side": a copied cookie must die too."""
    await signed_in(client)
    copied = {n: client.cookies.get(n) for n in ("access_token", "refresh_token")}

    response = await client.post("/api/auth/logout", headers=csrf(client))

    assert response.status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401, "browser cookies cleared"
    async with make_client(app) as replay:
        replay.cookies.set("access_token", copied["access_token"])
        replay.cookies.set("refresh_token", copied["refresh_token"], path="/api/auth")
        replay.cookies.set("csrf_token", "x")
        assert (await replay.get("/api/auth/me")).status_code == 401
        assert (await replay.post("/api/auth/refresh", headers={"X-CSRF-Token": "x"})).status_code == 401


async def test_logout_requires_csrf(client: httpx.AsyncClient) -> None:
    await signed_in(client)

    assert (await client.post("/api/auth/logout")).status_code == 403
    assert (await client.get("/api/auth/me")).status_code == 200, "a forged logout must not end the session"


async def test_logout_is_idempotent(client: httpx.AsyncClient) -> None:
    client.cookies.set("csrf_token", "x")

    assert (await client.post("/api/auth/logout", headers={"X-CSRF-Token": "x"})).status_code == 204


async def test_logging_out_one_device_leaves_another_signed_in(app, client: httpx.AsyncClient) -> None:
    await signed_in(client)
    async with make_client(app) as other:
        await other.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})

        await client.post("/api/auth/logout", headers=csrf(client))

        assert (await other.get("/api/auth/me")).status_code == 200


# --- tokens are hashed at rest ------------------------------------------


async def test_database_holds_hashes_not_tokens(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    await signed_in(client)
    access, refresh = client.cookies.get("access_token"), client.cookies.get("refresh_token")

    rows = (await db_session.execute(text("SELECT access_token_hash, refresh_token_hash FROM auth_sessions"))).all()

    stored = {value for row in rows for value in row}
    assert access not in stored and refresh not in stored
    assert all(len(value) == 64 for value in stored)
