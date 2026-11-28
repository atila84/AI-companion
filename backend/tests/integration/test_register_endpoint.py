"""Integration tests for `POST /api/auth/register` (S1.2.1).

Runs against the real local Postgres with the `users` table already migrated
(`alembic upgrade head`). Each test works inside an outer transaction that is
rolled back at the end, so the service's `commit` only releases a savepoint and
no row is ever left behind. Skipped when the database or table is unavailable.
"""

import os
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter
from src.config import Settings
from src.db import build_engine, get_session

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
URL = "/api/auth/register"
PASSWORD = "correct horse battery"


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """A session whose every write is rolled back when the test ends."""
    settings = Settings(_env_file=None, anthropic_api_key="x", database_url=LOCAL_URL)  # type: ignore[call-arg]
    engine = build_engine(settings)
    try:
        connection = await engine.connect()
    except OSError:
        await engine.dispose()
        pytest.skip(f"no Postgres at {LOCAL_URL}")

    try:
        has_table = (await connection.execute(text("SELECT to_regclass('public.users')"))).scalar()
        await connection.rollback()  # end the autobegun transaction before opening our own
        if not has_table:
            pytest.skip("users table missing: run `alembic upgrade head`")

        outer = await connection.begin()
        # create_savepoint: the service's commit() releases a savepoint, not `outer`.
        session = AsyncSession(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()
    finally:
        await connection.close()
        await engine.dispose()


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    _auth_rate_limiter.cache_clear()
    try:
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        app.dependency_overrides.pop(get_session, None)
        _auth_rate_limiter.cache_clear()


async def test_register_creates_an_account(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, json={"email": "Ada@Example.com", "password": PASSWORD})

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "ada@example.com"
    assert body["tier"] == "free"
    assert set(body) == {"id", "email", "tier", "created_at"}


async def test_response_never_contains_password_or_hash(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, json={"email": "a@example.com", "password": PASSWORD})

    assert PASSWORD not in response.text
    assert "argon2" not in response.text


async def test_password_is_stored_as_argon2id(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    await client.post(URL, json={"email": "hash@example.com", "password": PASSWORD})

    stored = (await db_session.execute(text("SELECT password_hash FROM users WHERE email='hash@example.com'"))).scalar()

    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


async def test_duplicate_email_returns_409(client: httpx.AsyncClient) -> None:
    await client.post(URL, json={"email": "dup@example.com", "password": PASSWORD})

    response = await client.post(URL, json={"email": "DUP@example.com", "password": PASSWORD})

    assert response.status_code == 409


async def test_weak_password_returns_422_without_echoing_it(client: httpx.AsyncClient) -> None:
    weak = "Sh0rt-pw!"

    response = await client.post(URL, json={"email": "w@example.com", "password": weak})

    assert response.status_code == 422
    assert weak not in response.text
    assert response.json()["detail"][0]["loc"] == ["body", "password"]


async def test_invalid_email_returns_422(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, json={"email": "nope", "password": PASSWORD})

    assert response.status_code == 422


async def test_rate_limit_returns_429_with_retry_after(client: httpx.AsyncClient) -> None:
    statuses = [
        (await client.post(URL, json={"email": f"u{i}@example.com", "password": PASSWORD})).status_code
        for i in range(6)
    ]

    assert statuses[:5] == [201] * 5
    assert statuses[5] == 429
    blocked = await client.post(URL, json={"email": "x@example.com", "password": PASSWORD})
    assert int(blocked.headers["Retry-After"]) >= 1
