"""Integration tests for usage metering (S4.2.1) on real Postgres.

Acceptance criteria: cost per user for a period is a single query, and media is metered separately.
"""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_provider_resolver, get_settings, get_usage_meter
from src.db import get_session
from src.models.usage import UsageEvent
from src.repositories.usage_repository import UsageRepository, UsageUnitOfWork
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.usage.meter import DbUsageLog, UsageMeter
from src.services.usage.pricing import UsagePricing

PASSWORD = "correct horse battery"
NOW = datetime.now(timezone.utc)
WINDOW = (NOW - timedelta(hours=1), NOW + timedelta(hours=1))


async def make_user(db: AsyncSession, email: str) -> uuid.UUID:
    return (await db.execute(
        text("insert into users (id, email, tier) values (gen_random_uuid(), :e, 'free') returning id"), {"e": email}
    )).scalar_one()


def ev(user: uuid.UUID | None, kind: str, cost: int, **kw: object) -> UsageEvent:
    return UsageEvent(user_id=user, kind=kind, model_id="m", cost_micros=cost, **kw)  # type: ignore[arg-type]


# --- the headline query ----------------------------------------------------------------------------------------


async def test_cost_per_user_for_a_period_is_one_query_most_expensive_first(db_session: AsyncSession) -> None:
    a, b = await make_user(db_session, "a@example.com"), await make_user(db_session, "b@example.com")
    repo = UsageRepository(db_session)
    for e in (
        ev(a, "chat", 1_000, input_tokens=100, output_tokens=50), ev(a, "chat", 2_000, input_tokens=200, output_tokens=80),
        ev(a, "image", 40_000, units=1), ev(a, "video", 1_000_000, units=1),
        ev(b, "chat", 500, input_tokens=10, output_tokens=5), ev(None, "chat", 700),
        ev(b, "chat", 0, priced=False),
    ):
        await repo.add(e)

    statements: list[str] = []
    sync_engine = db_session.bind.sync_engine  # type: ignore[union-attr]

    def count(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
        statements.append(statement)

    event.listen(sync_engine, "before_cursor_execute", count)
    try:
        rows = await repo.cost_by_user(*WINDOW)
    finally:
        event.remove(sync_engine, "before_cursor_execute", count)

    assert len(statements) == 1, "cost per user for a period is a single query"
    assert rows[0].user_id == a and rows[0].kind == "video" and rows[0].cost_micros == 1_000_000, "most expensive first"
    by = {(r.user_id, r.kind): r for r in rows}
    assert (by[(a, "chat")].events, by[(a, "chat")].input_tokens, by[(a, "chat")].output_tokens, by[(a, "chat")].cost_micros) == (2, 300, 130, 3_000)
    assert by[(a, "image")].units == 1 and by[(a, "video")].units == 1, "media is metered separately from chat"
    assert by[(b, "chat")].events == 2 and by[(b, "chat")].unpriced_events == 1, "an unpriced event shows the cost is a floor"
    assert by[(None, "chat")].cost_micros == 700, "anonymous usage is grouped, not dropped"
    assert round(by[(a, "chat")].cost_usd, 6) == 0.003


async def test_the_period_and_the_user_filter_are_honoured(db_session: AsyncSession) -> None:
    a, b = await make_user(db_session, "a@example.com"), await make_user(db_session, "b@example.com")
    repo = UsageRepository(db_session)
    await repo.add(ev(a, "chat", 100))
    await repo.add(ev(b, "chat", 900))

    only_a = await repo.cost_by_user(*WINDOW, user_id=a)
    assert [(r.user_id, r.cost_micros) for r in only_a] == [(a, 100)]
    assert await repo.cost_by_user(NOW - timedelta(days=30), NOW - timedelta(days=29)) == []
    assert await repo.cost_by_user(NOW + timedelta(hours=2), NOW + timedelta(hours=3)) == []


async def test_deleting_a_user_keeps_what_their_usage_cost(db_session: AsyncSession) -> None:
    a = await make_user(db_session, "a@example.com")
    repo = UsageRepository(db_session)
    await repo.add(ev(a, "video", 1_000_000, units=1))

    await db_session.execute(text("delete from users"))

    [row] = await repo.cost_by_user(*WINDOW)
    assert row.user_id is None and row.cost_micros == 1_000_000, "the business's cost accounting must not shrink"


async def test_the_table_holds_no_message_text(db_session: AsyncSession) -> None:
    columns = (await db_session.execute(
        text("select column_name from information_schema.columns where table_name = 'usage_events'")
    )).scalars().all()
    assert set(columns) == {
        "id", "user_id", "session_id", "kind", "model_id", "input_tokens", "output_tokens", "units",
        "cost_micros", "priced", "created_at",
    }, "any new column must be justified: user words must never be stored here"


async def test_negative_amounts_and_unknown_kinds_are_refused_by_the_database(db_session: AsyncSession) -> None:
    from sqlalchemy.exc import IntegrityError

    for statement in (
        "insert into usage_events (id, kind, cost_micros) values (gen_random_uuid(), 'chat', -1)",
        "insert into usage_events (id, kind) values (gen_random_uuid(), 'teleport')",
    ):
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await db_session.execute(text(statement))


# --- end to end through the API ---------------------------------------------------------------------------------


class Provider(CompanionModelProvider):
    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        yield "Hello there, "
        yield "friend."


class Resolver:
    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        return Provider(), ProviderConfig(model="m", catalog_id="claude/claude-opus-5"), False


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.usage_events')"))).scalar():
        pytest.skip("usage_events table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    @asynccontextmanager
    async def scope() -> AsyncIterator[UsageUnitOfWork]:
        yield UsageUnitOfWork(db_session)

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_provider_resolver] = lambda: Resolver()
    # The real meter and recorder, writing through the test's rolled-back session.
    app.dependency_overrides[get_usage_meter] = lambda: UsageMeter(UsagePricing(get_settings()), DbUsageLog(lambda: scope()))
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_provider_resolver):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


async def test_a_saved_chat_turn_is_attributed_to_the_user_and_sizes_the_stored_messages(app, db_session) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        csrf = {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}
        me = (await client.get("/api/auth/me")).json()["id"]
        session = (await client.post("/api/sessions", json={}, headers=csrf)).json()["id"]

        await client.post(
            "/api/chat/stream", headers=csrf,
            json={"session_id": session, "messages": [{"role": "user", "content": "tell me a story please"}]},
        )

    rows = (await db_session.execute(text("select user_id, session_id, kind, model_id, output_tokens, cost_micros, priced from usage_events"))).all()
    assert len(rows) == 1
    user_id, session_id, kind, model_id, out_tokens, cost, priced = rows[0]
    assert (str(user_id), str(session_id), kind, model_id, priced) == (me, session, "chat", "claude/claude-opus-5", True)
    assert out_tokens == 7 and cost > 0
    sizes = (await db_session.execute(text("select role, token_count from messages order by created_at"))).all()
    assert sizes == [("user", 8), ("assistant", 7)], "messages.token_count is finally filled in"


async def test_an_anonymous_chat_is_metered_without_a_user(app, db_session) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        await anon.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hello there friend"}]})

    assert (await db_session.execute(text("select user_id from usage_events"))).scalars().all() == [None]


async def test_a_crisis_message_that_never_reaches_the_model_is_not_metered(app, db_session) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        await anon.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "I want to die"}]})

    assert (await db_session.execute(text("select count(*) from usage_events"))).scalar() == 0


async def test_a_picture_redone_costs_but_does_not_use_up_the_users_pictures(db_session: AsyncSession) -> None:
    """S8.11: the database accepts `image_retry`; it counts toward cost, never toward the daily picture allowance."""
    a = await make_user(db_session, "retry@example.com")
    repo = UsageRepository(db_session)
    await repo.add(ev(a, "image", 0, units=1))
    await repo.add(ev(a, "image_retry", 40_000, units=1))

    usage = await repo.window_usage(a, NOW - timedelta(hours=1))

    assert usage.images == 1 and usage.cost_micros == 40_000
