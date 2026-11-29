"""Integration tests for crisis-event records (S3.2.2) on real Postgres.

Acceptance criterion: every crisis intervention writes exactly one row, and no row holds message text.
"""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_crisis_event_log, get_provider_resolver
from src.db import get_session
from src.models.crisis_event import CrisisEvent
from src.models.request_context import RequestContext
from src.repositories.crisis_event_repository import CrisisEventRepository, CrisisEventUnitOfWork
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.safety.crisis_log import DbCrisisEventLog

PASSWORD = "correct horse battery"


class Provider(CompanionModelProvider):
    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        yield "I'm here."


class Resolver:
    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        return Provider(), ProviderConfig(model="m"), False


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.crisis_events')"))).scalar():
        pytest.skip("crisis_events table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    @asynccontextmanager
    async def scope() -> AsyncIterator[CrisisEventUnitOfWork]:
        yield CrisisEventUnitOfWork(db_session)

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_provider_resolver] = lambda: Resolver()
    # The real recorder, writing through the test's rolled-back session (it overrides the autouse in-memory log).
    app.dependency_overrides[get_crisis_event_log] = lambda: DbCrisisEventLog(lambda: scope())
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_provider_resolver):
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


async def say(client: httpx.AsyncClient, content: str, session_id: str | None = None) -> httpx.Response:
    body: dict = {"messages": [{"role": "user", "content": content}]}
    if session_id:
        body["session_id"] = session_id
    return await client.post("/api/chat/stream", json=body, headers=csrf(client))


async def rows(db: AsyncSession) -> list:
    return (await db.execute(text("select user_id, session_id, source, level, category, signals from crisis_events order by occurred_at"))).all()


async def test_a_signed_in_saved_chat_intervention_writes_one_row_with_user_and_session(ada, db_session) -> None:
    session = (await ada.post("/api/sessions", json={}, headers=csrf(ada))).json()["id"]
    me = (await ada.get("/api/auth/me")).json()["id"]

    response = await say(ada, "I keep thinking about killing myself", session)

    assert '"type":"crisis"' in response.text
    stored = await rows(db_session)
    assert len(stored) == 1
    user_id, session_id, source, level, category, signals = stored[0]
    assert (str(user_id), str(session_id), source, level, category) == (me, session, "user_message", "active", "suicide")
    assert signals and all(isinstance(s, str) for s in signals)


async def test_an_anonymous_visitor_is_recorded_too_with_no_user(app, db_session) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        await say(anon, "I wish I could just disappear")

    stored = await rows(db_session)
    assert len(stored) == 1 and stored[0][0] is None and stored[0][3] == "passive"


async def test_each_intervention_is_its_own_row_and_ordinary_chat_writes_none(ada, db_session) -> None:
    await say(ada, "hello, how are you today?")
    await say(ada, "Have you seen Suicide Squad?")
    assert await rows(db_session) == []

    await say(ada, "I want to die")
    await say(ada, "I'm going to end my life tonight")

    assert [r[3] for r in await rows(db_session)] == ["active", "imminent"]


async def test_the_table_holds_no_message_text(ada, db_session) -> None:
    columns = (await db_session.execute(
        text("select column_name from information_schema.columns where table_name = 'crisis_events'")
    )).scalars().all()
    assert set(columns) == {"id", "user_id", "session_id", "source", "level", "category", "signals", "occurred_at"}, (
        "any new column must be justified: user words must never be stored here"
    )

    await say(ada, "my name is Zebediah Quillfeather and I want to kill myself")
    dump = repr(await rows(db_session)).lower()
    assert "zebediah" not in dump and "kill myself" not in dump


async def test_events_survive_deleting_the_user_and_the_chat(ada, db_session) -> None:
    """The annual report counts interventions, so erasing an account must not erase that they happened."""
    session = (await ada.post("/api/sessions", json={}, headers=csrf(ada))).json()["id"]
    await say(ada, "I want to die", session)

    await ada.delete(f"/api/sessions/{session}", headers=csrf(ada))
    assert [(r[1]) for r in await rows(db_session)] == [None], "the chat is gone, the event stays"

    await db_session.execute(text("delete from users"))
    stored = await rows(db_session)
    assert len(stored) == 1 and stored[0][0] is None and stored[0][1] is None


async def test_the_annual_report_counts_by_level_and_category(db_session) -> None:
    repo = CrisisEventRepository(db_session)
    ctx = RequestContext(user_id=None)
    for level, category in (("passive", "suicide"), ("active", "suicide"), ("active", "self_harm"), ("imminent", "suicide")):
        await repo.add(CrisisEvent(context=ctx, source="user_message", level=level, category=category, signals=("x",)))
    await repo.add(CrisisEvent(context=ctx, source="model_reply"))

    now = datetime.now(timezone.utc)
    report = await repo.report(now - timedelta(days=1), now + timedelta(days=1))

    assert report.total == 5
    assert report.by_level == {"passive": 1, "active": 2, "imminent": 1, "model_reply": 1}
    assert report.by_category == {"suicide": 3, "self_harm": 1, "ungraded": 1}
    empty = await repo.report(now - timedelta(days=30), now - timedelta(days=29))
    assert empty.total == 0 and empty.by_level == {}


async def test_the_report_counts_distinct_signed_in_users(app, db_session) -> None:
    a, b = await signed_in(app, "a@example.com"), await signed_in(app, "b@example.com")
    try:
        await say(a, "I want to die")
        await say(a, "I want to die again")
        await say(b, "I wish I was dead")
    finally:
        await a.aclose()
        await b.aclose()
    now = datetime.now(timezone.utc)

    report = await CrisisEventRepository(db_session).report(now - timedelta(hours=1), now + timedelta(hours=1))

    assert report.total == 3 and report.distinct_users == 2
