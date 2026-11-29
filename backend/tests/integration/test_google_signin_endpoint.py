"""Integration tests for the Google sign-in routes (S1.2.2).

Google itself is replaced by a fake client; the database is real, and every
write is rolled back by the shared `db_session` fixture.
"""

import os
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_google_client
from src.db import get_session
from src.services.google_identity import GoogleAuthError, GoogleIdentity, pkce_challenge

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
START = "/api/auth/google/start"
CALLBACK = "/api/auth/google/callback"


class FakeGoogle:
    """Records what the route asked for and returns a canned identity."""

    def __init__(self, identity: GoogleIdentity | None = None, fail: bool = False) -> None:
        self.identity = identity or GoogleIdentity(sub="g-1", email="Grace@Example.com", email_verified=True)
        self.fail = fail
        self.exchanged: list[tuple[str, str]] = []

    def authorization_url(self, state: str, code_challenge: str) -> str:
        return f"https://accounts.example/auth?state={state}&challenge={code_challenge}"

    async def fetch_identity(self, code: str, code_verifier: str) -> GoogleIdentity:
        self.exchanged.append((code, code_verifier))
        if self.fail:
            raise GoogleAuthError("boom")
        return self.identity


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
async def client(db_session: AsyncSession, google: FakeGoogle) -> AsyncIterator[httpx.AsyncClient]:
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_google_client] = lambda: google
    _auth_rate_limiter.cache_clear()
    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
        ) as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)
        app.dependency_overrides.pop(get_google_client, None)
        _auth_rate_limiter.cache_clear()


async def _begin(client: httpx.AsyncClient) -> str:
    """Hit /start and return the `state` Google would echo back."""
    response = await client.get(START)
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


async def test_start_redirects_to_google_and_sets_httponly_cookies(client: httpx.AsyncClient) -> None:
    response = await client.get(START)

    assert response.status_code == 307
    query = parse_qs(urlparse(response.headers["location"]).query)
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 2
    assert all("HttpOnly" in c and "SameSite=lax" in c for c in cookies)
    assert any(f"g_oauth_state={query['state'][0]}" in c for c in cookies)
    verifier = next(c.split("g_oauth_verifier=")[1].split(";")[0] for c in cookies if "g_oauth_verifier" in c)
    assert query["challenge"][0] == pkce_challenge(verifier), "the challenge must derive from the cookie's verifier"


async def test_each_start_uses_a_fresh_state(client: httpx.AsyncClient) -> None:
    assert await _begin(client) != await _begin(client)


async def test_callback_creates_a_user(client: httpx.AsyncClient, google: FakeGoogle) -> None:
    state = await _begin(client)

    response = await client.get(CALLBACK, params={"code": "abc", "state": state})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "grace@example.com"
    assert set(body) == {"id", "email", "tier", "created_at", "has_password", "email_verified"}
    assert google.exchanged[0][0] == "abc", "the code was exchanged"
    assert google.exchanged[0][1], "with the PKCE verifier from the cookie"


async def test_callback_links_an_existing_password_account(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    registered = await client.post(
        "/api/auth/register", json={"email": "grace@example.com", "password": "correct horse battery"}
    )
    state = await _begin(client)

    response = await client.get(CALLBACK, params={"code": "abc", "state": state})

    assert response.json()["id"] == registered.json()["id"]
    row = (await db_session.execute(text("SELECT google_sub, password_hash FROM users"))).one()
    assert row.google_sub == "g-1"
    assert row.password_hash is None


async def test_second_sign_in_reuses_the_same_user(client: httpx.AsyncClient) -> None:
    first = await client.get(CALLBACK, params={"code": "a", "state": await _begin(client)})
    second = await client.get(CALLBACK, params={"code": "b", "state": await _begin(client)})

    assert first.json()["id"] == second.json()["id"]


async def test_callback_rejects_a_forged_state(client: httpx.AsyncClient, google: FakeGoogle) -> None:
    await _begin(client)

    response = await client.get(CALLBACK, params={"code": "abc", "state": "attacker-chosen"})

    assert response.status_code == 400
    assert google.exchanged == [], "must not contact Google on a bad state"


async def test_callback_without_the_cookies_is_rejected(client: httpx.AsyncClient, google: FakeGoogle) -> None:
    response = await client.get(CALLBACK, params={"code": "abc", "state": "anything"})

    assert response.status_code == 400
    assert google.exchanged == []


async def test_callback_when_the_user_declined(client: httpx.AsyncClient) -> None:
    await _begin(client)

    response = await client.get(CALLBACK, params={"error": "access_denied"})

    assert response.status_code == 400


async def test_unverified_google_email_is_forbidden(client: httpx.AsyncClient, google: FakeGoogle, db_session: AsyncSession) -> None:
    google.identity = GoogleIdentity(sub="g-9", email="x@example.com", email_verified=False)

    response = await client.get(CALLBACK, params={"code": "abc", "state": await _begin(client)})

    assert response.status_code == 403
    assert (await db_session.execute(text("SELECT count(*) FROM users"))).scalar() == 0


async def test_google_outage_is_a_502(client: httpx.AsyncClient, google: FakeGoogle) -> None:
    google.fail = True

    response = await client.get(CALLBACK, params={"code": "abc", "state": await _begin(client)})

    assert response.status_code == 502


async def test_routes_return_503_when_google_is_not_configured(db_session: AsyncSession) -> None:
    """Without credentials the real dependency must fail clearly, not obscurely."""
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.config import Settings, get_settings
    from src.main import app

    unconfigured = Settings(  # type: ignore[call-arg]
        _env_file=None,
        anthropic_api_key="x",
        database_url=LOCAL_URL,
        google_client_id=None,  # explicit: init kwargs beat any GOOGLE_* in the environment
        google_client_secret=None,
    )
    app.dependency_overrides[get_settings] = lambda: unconfigured
    try:
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            response = await http.get(START)
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert response.status_code == 503
    assert "GOOGLE_CLIENT_ID" in response.json()["detail"]


async def test_callback_starts_a_session(client: httpx.AsyncClient) -> None:
    await client.get(CALLBACK, params={"code": "abc", "state": await _begin(client)})

    me = await client.get("/api/auth/me")

    assert me.status_code == 200 and me.json()["email"] == "grace@example.com"
    assert client.cookies.get("csrf_token"), "the CSRF cookie is issued so refresh/logout work"
