"""Proving ownership of an email address (S6.6.1) through the real API on real Postgres."""

import asyncio
import os
import re
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_settings
from src.config import Settings
from src.db import get_session
from src.services.email.mailer import _CONSOLE
from tests.conftest import TEST_ENCRYPTION_KEY

PASSWORD = "correct horse battery"


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=TEST_ENCRYPTION_KEY, frontend_base_url="https://app.example.com",
        auth_rate_limit_max_requests=1000, email_verification_max_per_hour=3,
        billing_provider="dev_stub", billing_webhook_secret="s",
    )
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    _auth_rate_limiter.cache_clear()
    _CONSOLE.sent.clear()
    yield app
    for dep in (get_session, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


def csrf(c: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": c.cookies.get("csrf_token") or ""}


async def drain() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def signup(app, email: str = "ada@example.com") -> httpx.AsyncClient:  # noqa: ANN001
    c = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    assert (await c.post("/api/auth/register", json={"email": email, "password": PASSWORD})).status_code == 201
    await drain()
    return c


def token() -> str:
    return re.search(r"verify_token=([\w-]+)", _CONSOLE.sent[-1][2]).group(1)  # type: ignore[union-attr]


async def verified(c: httpx.AsyncClient) -> bool:
    return (await c.get("/api/auth/me")).json()["email_verified"]


async def test_signing_up_sends_one_link_and_starts_unverified(app) -> None:
    c = await signup(app)
    if True:
        assert len(_CONSOLE.sent) == 1 and _CONSOLE.sent[0][0] == "ada@example.com"
        assert "https://app.example.com/?verify_token=" in _CONSOLE.sent[0][2]
        assert await verified(c) is False


async def test_the_link_verifies_the_address_once(app) -> None:
    c = await signup(app)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        t = token()
        assert (await anon.post("/api/auth/verify-email", json={"token": t})).status_code == 204
        assert await verified(c) is True
        again = await anon.post("/api/auth/verify-email", json={"token": t})
        assert again.status_code == 400 and again.json()["detail"] == "invalid_or_expired_link"


async def test_a_wrong_or_expired_link_is_refused_the_same_way(app, db_session) -> None:
    c = await signup(app)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        t = token()
        await db_session.execute(text("update email_verifications set expires_at = now() - interval '1 minute'"))
        expired = await anon.post("/api/auth/verify-email", json={"token": t})
        unknown = await anon.post("/api/auth/verify-email", json={"token": "nope"})
        assert expired.status_code == unknown.status_code == 400 and expired.json() == unknown.json()
        assert await verified(c) is False


async def test_only_a_hash_of_the_link_is_stored(app, db_session) -> None:
    await signup(app)
    if True:
        stored = (await db_session.execute(text("select token_hash from email_verifications"))).scalar_one()
        assert stored != token() and len(stored) == 64


async def test_resending_replaces_the_old_link_and_is_throttled(app) -> None:
    c = await signup(app)
    if True:
        first = token()
        for _ in range(4):
            assert (await c.post("/api/auth/resend-verification", headers=csrf(c))).status_code == 202
            await drain()
        assert len(_CONSOLE.sent) == 3, "signup + 2 resends, then the hourly cap of 3 holds"
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
            assert (await anon.post("/api/auth/verify-email", json={"token": first})).status_code == 400
            assert (await anon.post("/api/auth/verify-email", json={"token": token()})).status_code == 204


async def test_a_verified_account_is_not_emailed_again(app) -> None:
    c = await signup(app)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        await anon.post("/api/auth/verify-email", json={"token": token()})
        _CONSOLE.sent.clear()
        await c.post("/api/auth/resend-verification", headers=csrf(c))
        await drain()
        assert _CONSOLE.sent == []


async def test_resending_needs_a_login_and_csrf(app) -> None:
    c = await signup(app)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.post("/api/auth/resend-verification")).status_code in (401, 403)
        assert (await c.post("/api/auth/resend-verification")).status_code == 403


async def test_subscribing_needs_a_confirmed_address(app) -> None:
    c = await signup(app)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        refused = await c.post("/api/billing/checkout", json={"plan": "companion"}, headers=csrf(c))
        assert refused.status_code == 403 and refused.json()["detail"] == "email_not_verified"
        await anon.post("/api/auth/verify-email", json={"token": token()})
        ok = await c.post("/api/billing/checkout", json={"plan": "companion"}, headers=csrf(c))
        assert ok.status_code == 200


async def test_deleting_the_account_removes_its_links(app, db_session) -> None:
    c = await signup(app)
    if True:
        await db_session.execute(text("delete from users"))
        assert (await db_session.execute(text("select count(*) from email_verifications"))).scalar_one() == 0
