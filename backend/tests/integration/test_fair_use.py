"""Fair-use enforcement through the real API (S4.2.2, S4.2.3) on real Postgres."""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _anonymous_chat_limiter, _auth_rate_limiter, get_provider_resolver, get_settings
from src.config import Settings, TierLimits
from src.db import get_session
from src.models.usage import UsageEvent
from src.repositories.usage_repository import UsageRepository
from src.services.providers.base import CompanionModelProvider, ProviderConfig

PASSWORD = "correct horse battery"


class Provider(CompanionModelProvider):
    def __init__(self) -> None:
        self.calls = 0

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        self.calls += 1
        yield "ok"


@pytest.fixture
async def provider() -> Provider:
    return Provider()


@pytest.fixture
async def app(db_session: AsyncSession, provider: Provider):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.usage_events')"))).scalar():
        pytest.skip("usage_events table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    class Resolver:
        def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
            return provider, ProviderConfig(model="m", catalog_id="claude/claude-opus-5"), False

    tight = Settings(
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=os.environ["MESSAGE_ENCRYPTION_KEYS"],
        tier_limits={"free": TierLimits(messages_per_day=2, images_per_day=1, videos_per_day=0, cost_budget_usd_per_day=1.0)},
        anonymous_chat_max_requests=3, anonymous_chat_window_seconds=3600,
    )  # type: ignore[arg-type]
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_provider_resolver] = lambda: Resolver()
    app.dependency_overrides[get_settings] = lambda: tight
    _auth_rate_limiter.cache_clear()
    _anonymous_chat_limiter.cache_clear()
    yield app
    for dep in (get_session, get_provider_resolver, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()
    _anonymous_chat_limiter.cache_clear()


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


async def my_id(client: httpx.AsyncClient) -> uuid.UUID:
    return uuid.UUID((await client.get("/api/auth/me")).json()["id"])


async def say(client: httpx.AsyncClient, text_: str = "hello there friend") -> httpx.Response:
    return await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": text_}]}, headers=csrf(client))


async def record(db: AsyncSession, user: uuid.UUID, kind: str, n: int = 1, cost: int = 0) -> None:
    repo = UsageRepository(db)
    for _ in range(n):
        await repo.add(UsageEvent(user_id=user, kind=kind, cost_micros=cost))  # type: ignore[arg-type]


# --- S4.2.2: limits -----------------------------------------------------------------------------------------------


async def test_a_user_within_their_allowance_chats_normally(ada, provider) -> None:
    assert (await say(ada)).status_code == 200 and provider.calls == 1


async def test_a_user_at_their_message_limit_gets_a_429_with_when_to_come_back_and_the_model_is_not_called(
    ada, db_session, provider
) -> None:
    await record(db_session, await my_id(ada), "chat", n=2)

    response = await say(ada)

    assert response.status_code == 429 and response.json()["detail"] == "usage_limit_reached"
    assert response.headers["X-Usage-Limit"] == "messages" and int(response.headers["Retry-After"]) > 0
    assert provider.calls == 0


async def test_media_has_its_own_allowance_and_video_can_be_stopped_while_chat_still_works(ada, db_session, provider) -> None:
    me = await my_id(ada)
    await record(db_session, me, "image", n=1)

    image = await say(ada, "send me a picture of a red fox")
    video = await say(ada, "make a video of a red fox running")
    chat = await say(ada, "tell me a story please")

    assert image.status_code == 429 and image.headers["X-Usage-Limit"] == "images"
    assert video.status_code == 429 and video.headers["X-Usage-Limit"] == "videos", "free tier: 0 videos"
    assert chat.status_code == 200


async def test_the_daily_budget_stops_everything_once_spent(ada, db_session) -> None:
    await record(db_session, await my_id(ada), "chat", n=1, cost=1_000_000)

    response = await say(ada)

    assert response.status_code == 429 and response.headers["X-Usage-Limit"] == "budget"


async def test_one_users_usage_never_limits_another(app, ada, db_session) -> None:
    await record(db_session, await my_id(ada), "chat", n=5)
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await say(bob)).status_code == 200
    finally:
        await bob.aclose()


async def test_old_usage_outside_the_window_does_not_count(ada, db_session) -> None:
    me = await my_id(ada)
    await record(db_session, me, "chat", n=5)
    await db_session.execute(text("update usage_events set created_at = now() - interval '2 days'"))

    assert (await say(ada)).status_code == 200


async def test_a_crisis_message_is_never_refused_for_a_quota(ada, db_session, provider) -> None:
    """Safety outranks limits, exactly as it outranks the age gate."""
    await record(db_session, await my_id(ada), "chat", n=50, cost=5_000_000)

    response = await say(ada, "I want to die")

    assert response.status_code == 200 and '"type":"crisis"' in response.text and "988" in response.text


async def test_a_limited_saved_chat_is_refused_before_the_message_is_saved(ada, db_session) -> None:
    await record(db_session, await my_id(ada), "chat", n=2)
    session = (await ada.post("/api/sessions", json={}, headers=csrf(ada))).json()["id"]

    response = await ada.post(
        "/api/chat/stream", headers=csrf(ada),
        json={"session_id": session, "messages": [{"role": "user", "content": "hello there friend"}]},
    )

    assert response.status_code == 429
    assert (await ada.get(f"/api/sessions/{session}/messages")).json() == [], "a refused request leaves no trace"


async def test_an_anonymous_visitor_is_bounded_by_address_not_unlimited(app, provider) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        codes = [(await anon.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi there friend"}]})).status_code
                 for _ in range(5)]

    assert codes == [200, 200, 200, 429, 429], "3 per window in this test's settings"
    assert provider.calls == 3


async def test_an_anonymous_crisis_message_is_not_counted_or_refused(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        for _ in range(6):
            response = await anon.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "I want to die"}]})
            assert response.status_code == 200 and '"type":"crisis"' in response.text


async def test_checking_a_limit_costs_one_query(ada, db_session) -> None:
    sync_engine = db_session.bind.sync_engine  # type: ignore[union-attr]
    statements: list[str] = []

    def count(conn, cursor, statement, *args):  # noqa: ANN001, ANN002, ANN202
        if "usage_events" in statement and "select" in statement.lower():
            statements.append(statement)

    event.listen(sync_engine, "before_cursor_execute", count)
    try:
        await say(ada)
    finally:
        event.remove(sync_engine, "before_cursor_execute", count)

    per_user = [s for s in statements if "usage_events.user_id =" in s]
    assert len(per_user) == 1, "one round trip to read the window"
    assert len(statements) == 2, "and one for the budget free use shares (S7.9)"


# --- S4.2.3: the user's own view ------------------------------------------------------------------------------------


async def test_a_user_sees_their_own_usage_against_their_limits(ada, db_session) -> None:
    await record(db_session, await my_id(ada), "chat", n=1, cost=250_000)
    await record(db_session, await my_id(ada), "image", n=1)

    body = (await ada.get("/api/usage")).json()

    assert body["tier"] == "free" and body["window_hours"] == 24
    assert body["messages"] == {"used": 1, "limit": 2}
    assert body["images"] == {"used": 1, "limit": 1} and body["videos"] == {"used": 0, "limit": 0}
    assert body["budget_used_percent"] == 25 and body["resets_in_seconds"] > 0
    assert "cost" not in " ".join(body.keys()), "internal dollar amounts are never shown to the user"


async def test_the_view_counts_only_the_users_own_usage_and_needs_a_login(app, ada, db_session) -> None:
    await record(db_session, await my_id(ada), "chat", n=2)
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await bob.get("/api/usage")).json()["messages"]["used"] == 0
    finally:
        await bob.aclose()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/usage")).status_code == 401


async def test_the_browser_is_allowed_to_read_when_a_limit_frees_up(app, ada, db_session) -> None:
    """Found live: without CORS `expose_headers` the UI could not see `Retry-After` and could only say "no"."""
    await record(db_session, await my_id(ada), "chat", n=2)

    response = await ada.post(
        "/api/chat/stream",
        json={"messages": [{"role": "user", "content": "hello there friend"}]},
        headers={**csrf(ada), "Origin": "http://localhost:5173"},
    )

    assert response.status_code == 429
    exposed = {h.strip().lower() for h in response.headers["access-control-expose-headers"].split(",")}
    assert {"retry-after", "x-usage-limit"} <= exposed
