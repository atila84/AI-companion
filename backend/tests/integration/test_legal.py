"""Terms and Privacy (S6.5.1): public documents, and acceptance recorded with its version."""

import os
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_settings
from src.api.routes.legal import LEGAL_VERSION
from src.config import Settings
from src.db import get_session
from tests.conftest import TEST_ENCRYPTION_KEY

PASSWORD = "correct horse battery"


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


def production(app) -> None:  # noqa: ANN001
    app.dependency_overrides[get_settings] = lambda: Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=TEST_ENCRYPTION_KEY, app_env="production", auth_cookie_secure=True, email_backend="smtp",
        free_model_id="openrouter/llama-3.1-8b-instruct",
        cors_allow_origins=["https://a.example.com"], frontend_base_url="https://a.example.com",
    )


def client(app) -> httpx.AsyncClient:  # noqa: ANN001
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_the_documents_are_public_and_versioned(app) -> None:
    async with client(app) as anon:
        body = (await anon.get("/api/legal")).json()

    assert body["version"] == LEGAL_VERSION
    assert "Terms of Service" in body["terms_markdown"] and "Privacy Policy" in body["privacy_markdown"]


async def test_the_privacy_policy_matches_what_the_product_really_does(app) -> None:
    async with client(app) as anon:
        privacy = (await anon.get("/api/legal")).json()["privacy_markdown"]

    for promise in ("encrypted at rest", "never your words", "Download all your data", "Delete your account", "documents"):
        assert promise in privacy


async def test_signing_up_with_the_current_version_records_it(app, db_session) -> None:
    async with client(app) as c:
        r = await c.post("/api/auth/register", json={"email": "a@example.com", "password": PASSWORD, "accepted_terms_version": LEGAL_VERSION})
        assert r.status_code == 201
        status = (await c.get("/api/legal/status")).json()

    assert status["up_to_date"] is True and status["accepted_version"] == LEGAL_VERSION and status["accepted_at"]


async def test_an_outdated_or_missing_version_is_handled(app) -> None:
    async with client(app) as c:
        stale = await c.post("/api/auth/register", json={"email": "a@example.com", "password": PASSWORD, "accepted_terms_version": "1999-01-01"})
        assert stale.status_code == 422 and stale.json()["detail"] == "terms_version_outdated"
        dev = await c.post("/api/auth/register", json={"email": "b@example.com", "password": PASSWORD})
        assert dev.status_code == 201 and (await c.get("/api/legal/status")).json()["up_to_date"] is False


async def test_production_refuses_an_account_that_did_not_accept(app) -> None:
    production(app)
    async with client(app) as c:
        refused = await c.post("/api/auth/register", json={"email": "a@example.com", "password": PASSWORD})
        ok = await c.post("/api/auth/register", json={"email": "a@example.com", "password": PASSWORD, "accepted_terms_version": LEGAL_VERSION})

    assert refused.status_code == 422 and refused.json()["detail"] == "terms_not_accepted" and ok.status_code == 201


async def test_a_changed_version_asks_again_and_acceptance_needs_the_current_one(app, db_session) -> None:
    async with client(app) as c:
        await c.post("/api/auth/register", json={"email": "a@example.com", "password": PASSWORD, "accepted_terms_version": LEGAL_VERSION})
        await db_session.execute(text("update users set terms_version = '2020-01-01'"))
        csrf = {"X-CSRF-Token": c.cookies.get("csrf_token") or ""}
        assert (await c.get("/api/legal/status")).json()["up_to_date"] is False

        assert (await c.post("/api/legal/accept", json={"version": "2020-01-01"}, headers=csrf)).status_code == 409
        assert (await c.post("/api/legal/accept", json={"version": LEGAL_VERSION})).status_code == 403, "needs CSRF"
        accepted = await c.post("/api/legal/accept", json={"version": LEGAL_VERSION}, headers=csrf)

    assert accepted.status_code == 200 and accepted.json()["up_to_date"] is True


async def test_status_needs_a_login(app) -> None:
    async with client(app) as anon:
        assert (await anon.get("/api/legal/status")).status_code == 401
