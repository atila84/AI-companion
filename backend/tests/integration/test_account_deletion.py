"""Deleting an account (S6.1.1) on real Postgres.

Acceptance criterion: after deletion no message, memory fact, summary, persona or credential of the user remains;
financial and safety records keep their rows with the person unlinked.
"""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_provider_resolver, get_settings
from src.config import Settings
from src.db import get_session
from src.models.crisis_event import CrisisEvent
from src.models.request_context import RequestContext
from src.models.usage import UsageEvent
from src.repositories.crisis_event_repository import CrisisEventRepository
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository
from src.repositories.message_repository import MessageRepository
from src.repositories.summary_repository import SessionSummaryRepository
from src.repositories.usage_repository import UsageRepository
from tests.conftest import TEST_ENCRYPTION_KEY

PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])

#: Every table with a foreign key to `users`, and what must happen to its rows when the user goes. A new table
#: that references users **fails the guard below until it is classified here**, so deletion cannot silently
#: leave personal data behind.
CASCADES = {"auth_sessions", "personas", "companions", "age_verifications"}  # (messages, memory_facts, session_summaries via companions)
RETAINED = {"usage_events", "crisis_events", "subscriptions", "invoices"}  # financial and safety records, person unlinked


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=os.environ["MESSAGE_ENCRYPTION_KEYS"],
        billing_provider="dev_stub", billing_webhook_secret=SecretStr("s"), age_verification_provider="dev_stub",
    )
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


async def signed_in(app, email: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    return client


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def count(db: AsyncSession, sql: str, **params: object) -> int:
    return (await db.execute(text(sql), params)).scalar() or 0


async def populate(app, db: AsyncSession, client: httpx.AsyncClient) -> uuid.UUID:
    """Give the user a row in every table that can hold something of theirs."""
    me = uuid.UUID((await client.get("/api/auth/me")).json()["id"])
    companion = uuid.UUID((await client.get("/api/companions")).json()[0]["id"])
    session = uuid.UUID((await client.post("/api/sessions", json={}, headers=csrf(client))).json()["id"])
    message = await MessageRepository(db, CIPHER).add(session_id=session, role="user", content="my secret")
    await MemoryRepository(db, CIPHER).add(
        companion_id=companion, category="other", key="pet", value="Rex", confidence=0.9, source_message_id=message.id
    )
    await SessionSummaryRepository(db, CIPHER).upsert(
        session_id=session, companion_id=companion, summary="They talked.", covers_from=message.created_at,
        covers_to=message.created_at, message_count=1,
    )
    await client.post("/api/billing/checkout", json={"plan": "companion"}, headers=csrf(client))  # first: it unlocks personas
    await client.post("/api/personas", json={"name": "Mine"}, headers=csrf(client))
    await client.post("/api/age-verification", headers=csrf(client))
    await UsageRepository(db).add(UsageEvent(user_id=me, kind="chat", cost_micros=1234))  # type: ignore[arg-type]
    await CrisisEventRepository(db).add(CrisisEvent(context=RequestContext(user_id=me), source="user_message", level="active", category="suicide", signals=("x",)))  # type: ignore[arg-type]
    return me


async def delete(client: httpx.AsyncClient, **body: object) -> httpx.Response:
    return await client.post("/api/account/delete", json=body, headers=csrf(client))


# --- the guard -----------------------------------------------------------------------------------------------------


async def test_every_table_that_references_users_has_been_classified(db_session: AsyncSession) -> None:
    rows = (await db_session.execute(text(
        """
        select c.conrelid::regclass::text, c.confdeltype::text
        from pg_constraint c where c.contype = 'f' and c.confrelid = 'users'::regclass
        """
    ))).all()

    found = {name: kind for name, kind in rows}
    assert set(found) == CASCADES | RETAINED, (
        f"a table now references users that deletion does not know about: {set(found) ^ (CASCADES | RETAINED)}. "
        "Decide whether its rows are personal data (CASCADE) or a record that must outlive the person (SET NULL), "
        "and add it to CASCADES or RETAINED in this test."
    )
    assert all(found[t] == "c" for t in CASCADES), "personal data must cascade"
    assert all(found[t] == "n" for t in RETAINED), "records that outlive the person must be SET NULL, never cascade"


# --- deleting -------------------------------------------------------------------------------------------------------


async def test_deleting_removes_everything_personal_and_keeps_only_unlinked_records(app, db_session) -> None:
    ada = await signed_in(app, "ada@example.com")
    me = await populate(app, db_session, ada)
    try:
        response = await delete(ada, password=PASSWORD)

        assert response.status_code == 204
        assert count_sync(await db_session.execute(text("select count(*) from users where id = :i"), {"i": me})) == 0
        for table in ("auth_sessions", "personas", "companions", "age_verifications", "chat_sessions", "messages",
                      "memory_facts", "session_summaries"):
            owned = await count(db_session, f"select count(*) from {table}" + (" where user_id is not null" if table in ("auth_sessions", "personas", "age_verifications") else ""))
            assert owned == 0, f"{table} still holds something of the deleted user"
        for table in ("usage_events", "crisis_events", "subscriptions", "invoices"):
            assert await count(db_session, f"select count(*) from {table}") == 1, f"{table} must keep its record"
            assert await count(db_session, f"select count(user_id) from {table}") == 0, f"{table} must no longer point at the person"
    finally:
        await ada.aclose()


def count_sync(result) -> int:  # noqa: ANN001
    return result.scalar() or 0


async def test_the_session_ends_and_the_old_credentials_stop_working(app, db_session) -> None:
    ada = await signed_in(app, "ada@example.com")
    await delete(ada, password=PASSWORD)

    assert (await ada.get("/api/auth/me")).status_code == 401
    login = await ada.post("/api/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    assert login.status_code == 401
    # The email is free again: a new person can register with it.
    assert (await ada.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})).status_code == 201
    await ada.aclose()


async def test_the_users_billing_is_stopped_so_a_deleted_account_is_never_charged_again(app, db_session) -> None:
    ada = await signed_in(app, "ada@example.com")
    await ada.post("/api/billing/checkout", json={"plan": "intimate"}, headers=csrf(ada))

    await delete(ada, password=PASSWORD)

    row = (await db_session.execute(text("select cancel_at_period_end, user_id from subscriptions"))).one()
    assert row[0] is True and row[1] is None
    await ada.aclose()


# --- refusals ---------------------------------------------------------------------------------------------------------


async def test_a_wrong_password_deletes_nothing(app, db_session) -> None:
    ada = await signed_in(app, "ada@example.com")
    await populate(app, db_session, ada)

    for body in ({"password": "not my password"}, {}, {"password": ""}, {"confirm_email": "ada@example.com"}):
        response = await delete(ada, **body)
        assert response.status_code == 403 and response.json() == {"detail": "invalid_credentials"}, body

    assert (await ada.get("/api/auth/me")).status_code == 200
    assert await count(db_session, "select count(*) from messages") == 1
    await ada.aclose()


async def test_it_needs_a_login_and_the_csrf_header_and_nothing_extra(app, db_session) -> None:
    ada = await signed_in(app, "ada@example.com")
    assert (await ada.post("/api/account/delete", json={"password": PASSWORD})).status_code == 403, "needs CSRF"
    assert (await delete(ada, password=PASSWORD, delete_everyone=True)).status_code == 422
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.post("/api/account/delete", json={"password": PASSWORD})).status_code in (401, 403)
    assert (await ada.get("/api/auth/me")).status_code == 200
    await ada.aclose()


async def test_it_only_ever_deletes_the_signed_in_users_own_account(app, db_session) -> None:
    ada, bob = await signed_in(app, "ada@example.com"), await signed_in(app, "bob@example.com")
    bob_id = await populate(app, db_session, bob)
    try:
        await populate(app, db_session, ada)
        await delete(ada, password=PASSWORD)

        assert (await bob.get("/api/auth/me")).status_code == 200
        assert await count(db_session, "select count(*) from users where id = :i", i=bob_id) == 1
        assert await count(db_session, "select count(*) from messages") == 1, "Bob's message is untouched"
        assert await count(db_session, "select count(*) from personas where user_id = :i", i=bob_id) == 1
    finally:
        await ada.aclose()
        await bob.aclose()


async def test_the_starter_personas_survive_every_deletion(app, db_session) -> None:
    before = await count(db_session, "select count(*) from personas where user_id is null")
    ada = await signed_in(app, "ada@example.com")
    await delete(ada, password=PASSWORD)

    assert before >= 3 and await count(db_session, "select count(*) from personas where user_id is null") == before
    await ada.aclose()
