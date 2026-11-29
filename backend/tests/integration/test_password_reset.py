"""Forgot, reset, change and sign out everywhere (S6.2) through the real API on real Postgres."""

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

OLD, NEW = "correct horse battery", "a brand new passphrase"


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.password_resets')"))).scalar():
        pytest.skip("password_resets table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=TEST_ENCRYPTION_KEY, frontend_base_url="https://app.example.com",
        auth_rate_limit_max_requests=1000, password_reset_max_per_hour=3,
    )
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    _auth_rate_limiter.cache_clear()
    _CONSOLE.sent.clear()
    yield app
    for dep in (get_session, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


async def client_for(app, *, register: str | None = "ada@example.com") -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    if register:
        await client.post("/api/auth/register", json={"email": register, "password": OLD})
        _CONSOLE.sent.clear()  # the verification email sent at sign-up is not what these tests count
    return client


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def drain() -> None:
    """Let the detached email sends run, as they do right after a real response."""
    for _ in range(5):
        await asyncio.sleep(0)


async def forgot(client: httpx.AsyncClient, email: str) -> httpx.Response:
    response = await client.post("/api/auth/forgot-password", json={"email": email})
    await drain()
    return response


def emailed_token() -> str:
    body = _CONSOLE.sent[-1][2]
    return re.search(r"reset_token=([\w-]+)", body).group(1)  # type: ignore[union-attr]


async def login(client: httpx.AsyncClient, password: str, email: str = "ada@example.com") -> httpx.Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


# --- S6.2.1: forgot and reset -------------------------------------------------------------------------------------


async def test_the_whole_flow_forgot_email_link_new_password_sign_in(app) -> None:
    ada = await client_for(app)
    try:
        assert (await ada.get("/api/auth/me")).status_code == 200, "signed in before"
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as visitor:
            assert (await forgot(visitor, "ada@example.com")).status_code == 202
            token = emailed_token()
            assert _CONSOLE.sent[-1][0] == "ada@example.com" and "https://app.example.com/?reset_token=" in _CONSOLE.sent[-1][2]

            reset = await visitor.post("/api/auth/reset-password", json={"token": token, "new_password": NEW})
            assert reset.status_code == 204
            await drain()

            assert (await login(visitor, OLD)).status_code == 401, "the old password is dead"
            assert (await login(visitor, NEW)).status_code == 200
        assert (await ada.get("/api/auth/me")).status_code == 401, "every other session was ended"
        assert "was changed" in _CONSOLE.sent[-1][1], "and the owner is told"
    finally:
        await ada.aclose()


async def test_asking_for_a_reset_reveals_nothing_about_which_addresses_have_accounts(app) -> None:
    ada = await client_for(app)
    try:
        known = await forgot(ada, "ada@example.com")
        unknown = await forgot(ada, "nobody@example.com")

        assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
        assert known.content == unknown.content, "the bodies are byte-for-byte identical"
        assert known.headers.get("content-length") == unknown.headers.get("content-length")
        assert len(_CONSOLE.sent) == 1, "only the real account got an email, and nothing in the response says so"
    finally:
        await ada.aclose()


async def test_a_google_only_account_is_told_so_and_gets_no_link(app, db_session) -> None:
    ada = await client_for(app)
    try:
        await db_session.execute(text("update users set password_hash = null, google_sub = 'g-123'"))

        response = await forgot(ada, "ada@example.com")

        assert response.status_code == 202 and "Google" in _CONSOLE.sent[-1][2] and "reset_token" not in _CONSOLE.sent[-1][2]
        assert (await db_session.execute(text("select count(*) from password_resets"))).scalar() == 0
    finally:
        await ada.aclose()


async def test_the_database_holds_only_a_hash_of_the_link(app, db_session) -> None:
    ada = await client_for(app)
    try:
        await forgot(ada, "ada@example.com")
        token = emailed_token()

        stored = (await db_session.execute(text("select token_hash from password_resets"))).scalar_one()

        assert stored != token and token not in stored and len(stored) == 64
        columns = (await db_session.execute(text("select column_name from information_schema.columns where table_name = 'password_resets'"))).scalars().all()
        assert "token" not in columns
    finally:
        await ada.aclose()


async def test_a_link_works_once_expires_and_cannot_be_guessed(app, db_session) -> None:
    ada = await client_for(app)
    try:
        await forgot(ada, "ada@example.com")
        token = emailed_token()

        first = await ada.post("/api/auth/reset-password", json={"token": token, "new_password": NEW})
        again = await ada.post("/api/auth/reset-password", json={"token": token, "new_password": "yet another passphrase"})
        guess = await ada.post("/api/auth/reset-password", json={"token": "A" * 43, "new_password": NEW})

        assert first.status_code == 204
        for refused in (again, guess):
            assert refused.status_code == 400 and refused.json() == {"detail": "invalid_or_expired_link"}

        await forgot(ada, "ada@example.com")
        await db_session.execute(text("update password_resets set expires_at = now() - interval '1 minute' where used_at is null"))
        expired = await ada.post("/api/auth/reset-password", json={"token": emailed_token(), "new_password": "expired passphrase!"})
        assert expired.status_code == 400 and expired.json() == again.json(), "expired looks exactly like used or unknown"
        assert (await login(ada, NEW)).status_code == 200
    finally:
        await ada.aclose()


async def test_using_a_link_is_one_atomic_statement_so_two_racing_uses_cannot_both_win(app, db_session) -> None:
    """The guarantee is in the SQL: `UPDATE ... WHERE used_at IS NULL AND expires_at > now RETURNING user_id`. (A shared
    test session cannot run two requests at once, so assert the statement itself.)"""
    from sqlalchemy import event

    from src.repositories.password_reset_repository import PasswordResetRepository
    from src.services.session_service import hash_token

    ada = await client_for(app)
    try:
        await forgot(ada, "ada@example.com")
        digest = hash_token(emailed_token())
        statements: list[str] = []
        sync_engine = db_session.bind.sync_engine  # type: ignore[union-attr]

        def capture(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
            statements.append(statement)

        event.listen(sync_engine, "before_cursor_execute", capture)
        try:
            from datetime import datetime, timezone

            repo = PasswordResetRepository(db_session)
            now = datetime.now(timezone.utc)
            first, second = await repo.consume(digest, now), await repo.consume(digest, now)
        finally:
            event.remove(sync_engine, "before_cursor_execute", capture)

        assert first is not None and second is None
        updates = [q for q in statements if q.lstrip().upper().startswith("UPDATE PASSWORD_RESETS")]
        assert len(updates) == 2 and all("RETURNING" in q.upper() and "USED_AT IS NULL" in q.upper() for q in updates)
        assert not any(q.lstrip().upper().startswith("SELECT") and "password_resets" in q for q in statements), (
            "no separate read-then-write: that is the race"
        )
    finally:
        await ada.aclose()


async def test_the_new_password_must_meet_the_same_policy_as_registration(app) -> None:
    ada = await client_for(app)
    try:
        await forgot(ada, "ada@example.com")
        token = emailed_token()
        for bad in ("tooShort!", "x" * 129, ""):
            response = await ada.post("/api/auth/reset-password", json={"token": token, "new_password": bad})
            assert response.status_code == 422
            assert not bad or bad not in response.text, "a rejected password is never echoed back"
        assert (await ada.post("/api/auth/reset-password", json={"token": token, "new_password": NEW})).status_code == 204, (
            "a rejected attempt did not burn the link"
        )
    finally:
        await ada.aclose()


async def test_a_mailbox_cannot_be_flooded_with_reset_emails(app) -> None:
    ada = await client_for(app)
    try:
        for _ in range(7):
            assert (await forgot(ada, "ada@example.com")).status_code == 202
        assert len(_CONSOLE.sent) == 3, "settings cap it at 3 an hour; the response never changes"
    finally:
        await ada.aclose()


async def test_the_forgot_password_endpoint_is_rate_limited_by_address(app) -> None:
    from src.api.deps import get_settings as gs

    tight = Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=TEST_ENCRYPTION_KEY, auth_rate_limit_max_requests=2,
    )
    app.dependency_overrides[gs] = lambda: tight
    _auth_rate_limiter.cache_clear()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        codes = [(await anon.post("/api/auth/forgot-password", json={"email": f"x{i}@example.com"})).status_code for i in range(4)]
    assert codes == [202, 202, 429, 429]


# --- S6.2.2: change password and sign out everywhere ------------------------------------------------------------------


async def test_changing_the_password_keeps_this_device_and_signs_out_the_others(app) -> None:
    phone, laptop = await client_for(app), await client_for(app, register=None)
    try:
        await login(laptop, OLD)
        assert (await laptop.get("/api/auth/me")).status_code == 200

        response = await phone.post("/api/auth/change-password", json={"current_password": OLD, "new_password": NEW}, headers=csrf(phone))
        await drain()

        assert response.status_code == 204
        assert (await phone.get("/api/auth/me")).status_code == 200, "the device that changed it stays signed in"
        assert (await laptop.get("/api/auth/me")).status_code == 401, "every other device is signed out"
        assert (await login(laptop, OLD)).status_code == 401 and (await login(laptop, NEW)).status_code == 200
        assert "was changed" in _CONSOLE.sent[-1][1]
    finally:
        await phone.aclose()
        await laptop.aclose()


async def test_a_wrong_current_password_changes_nothing_and_signs_nobody_out(app) -> None:
    ada = await client_for(app)
    try:
        for current in ("not it", " "):
            response = await ada.post("/api/auth/change-password", json={"current_password": current, "new_password": NEW}, headers=csrf(ada))
            assert response.status_code == 403 and response.json() == {"detail": "invalid_credentials"}
        assert (await ada.get("/api/auth/me")).status_code == 200 and (await login(ada, OLD)).status_code == 200
    finally:
        await ada.aclose()


async def test_change_password_needs_a_login_csrf_and_a_valid_new_password(app) -> None:
    ada = await client_for(app)
    try:
        assert (await ada.post("/api/auth/change-password", json={"current_password": OLD, "new_password": NEW})).status_code == 403
        assert (await ada.post("/api/auth/change-password", json={"current_password": OLD, "new_password": "short"}, headers=csrf(ada))).status_code == 422
        async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
            assert (await anon.post("/api/auth/change-password", json={"current_password": OLD, "new_password": NEW})).status_code in (401, 403)
    finally:
        await ada.aclose()


async def test_sign_out_everywhere_ends_every_session_including_this_one(app) -> None:
    phone, laptop = await client_for(app), await client_for(app, register=None)
    try:
        await login(laptop, OLD)

        response = await phone.post("/api/auth/logout-everywhere", headers=csrf(phone))

        assert response.status_code == 204
        assert (await phone.get("/api/auth/me")).status_code == 401 and (await laptop.get("/api/auth/me")).status_code == 401
        assert (await login(laptop, OLD)).status_code == 200, "the password is unchanged: this only ends sessions"
    finally:
        await phone.aclose()
        await laptop.aclose()


async def test_one_users_password_actions_never_touch_another(app) -> None:
    ada, bob = await client_for(app), await client_for(app, register="bob@example.com")
    try:
        await ada.post("/api/auth/logout-everywhere", headers=csrf(ada))
        assert (await bob.get("/api/auth/me")).status_code == 200
        await forgot(ada, "ada@example.com")
        await ada.post("/api/auth/reset-password", json={"token": emailed_token(), "new_password": NEW})
        assert (await bob.get("/api/auth/me")).status_code == 200
        assert (await login(bob, OLD, email="bob@example.com")).status_code == 200
    finally:
        await ada.aclose()
        await bob.aclose()
