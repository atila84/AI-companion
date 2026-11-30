"""Free use is generous for a person and bounded in total (S7.9), through the real route and Postgres."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text

from src.api.deps import _anonymous_chat_limiter, get_free_tier_policy
from src.config import Settings
from src.models.usage import MICROS_PER_USD, UsageEvent
from src.repositories.usage_repository import UsageRepository
from src.services.usage.free_tier import FreeCapacityReached, FreeTierPolicy
from tests.conftest import TEST_ENCRYPTION_KEY
from tests.integration.test_several_companions import RecordingChat, ada, app, chat  # noqa: F401 (fixtures)

FREE = "openrouter/llama-3.1-8b-instruct"
PRICEY = "claude/claude-opus-5"


class Chat(RecordingChat):
    def __init__(self) -> None:
        super().__init__()
        self.models: list[str | None] = []

    async def stream_response(self, request, persona=None, **_):  # noqa: ANN001, ANN003, ANN201
        self.models.append(request.model_id)
        yield 'data: {"type":"done","content":null}\n\n'

    async def stream_chunks(self, request, persona=None, **kw):  # noqa: ANN001, ANN003, ANN201
        self.models.append(request.model_id)
        async for chunk in super().stream_chunks(request, persona, **kw):
            yield chunk


@pytest.fixture
def chat() -> Chat:  # noqa: F811
    return Chat()


def settings(**over: object) -> Settings:
    base = dict(anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x",
                message_encryption_keys=TEST_ENCRYPTION_KEY, free_model_id=FREE, free_daily_budget_usd=1.0)
    return Settings(_env_file=None, **(base | over))  # type: ignore[arg-type]


@pytest.fixture
def policy(app, db_session):  # noqa: ANN001, ANN201, F811
    def use(**over: object) -> FreeTierPolicy:
        made = FreeTierPolicy(UsageRepository(db_session), settings(**over))
        app.dependency_overrides[get_free_tier_policy] = lambda: made
        return made

    _anonymous_chat_limiter.cache_clear()
    yield use
    app.dependency_overrides.pop(get_free_tier_policy, None)
    _anonymous_chat_limiter.cache_clear()


@pytest.fixture
async def guest(app):  # noqa: ANN001, ANN201, F811
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def ask(client: httpx.AsyncClient, **extra: object) -> httpx.Response:
    return await client.post(
        "/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}], "model_id": PRICEY, **extra}
    )


async def user_id(db, email: str = "ada@example.com"):  # noqa: ANN001, ANN201
    return (await db.execute(text("select id from users where email=:e"), {"e": email})).scalar_one()


async def set_tier(db, tier: str) -> None:  # noqa: ANN001
    await db.execute(text("update users set tier=:t where email='ada@example.com'"), {"t": tier})


async def spend(db, dollars: float, user=None) -> None:  # noqa: ANN001
    await UsageRepository(db).add(UsageEvent(
        user_id=user, session_id=None, kind="chat", model_id=PRICEY, input_tokens=1, output_tokens=1, units=1,
        cost_micros=int(dollars * MICROS_PER_USD), priced=True,
    ))


# --- the model -----------------------------------------------------------------------------


async def test_a_guest_cannot_choose_an_expensive_model(guest, policy, chat) -> None:
    policy()
    assert (await ask(guest)).status_code == 200
    assert chat.models == [FREE]


@pytest.mark.parametrize(("tier", "billing", "used"), [
    ("free", "dev_stub", FREE), ("mystery", "dev_stub", FREE), ("companion", "dev_stub", PRICEY),
    ("intimate", "dev_stub", PRICEY), ("free", "none", PRICEY),
])
async def test_which_tiers_choose_their_own_model(ada, policy, chat, db_session, tier, billing, used) -> None:  # noqa: F811
    policy(billing_provider=billing)
    session = (await ada.post("/api/sessions", json={})).json()["id"]
    await set_tier(db_session, tier)

    assert (await ask(ada)).status_code == 200
    assert (await ask(ada, session_id=session)).status_code == 200

    assert chat.models == [used, used]


async def test_closing_a_free_users_chat_does_not_summarise_on_the_default_model(app, ada, policy) -> None:  # noqa: F811
    from src.api.deps import get_conversation_service

    seen: list[str | None] = []

    class Conversation:
        async def close_session(self, user_id, session_id, persona, model_id):  # noqa: ANN001, ANN201
            seen.append(model_id)

    policy(billing_provider="dev_stub")
    session = (await ada.post("/api/sessions", json={})).json()["id"]
    app.dependency_overrides[get_conversation_service] = lambda: Conversation()

    await ada.post(f"/api/sessions/{session}/close")

    assert seen == [FREE]


# --- the shared budget ------------------------------------------------------------------------


async def test_when_free_use_has_spent_the_budget_guests_and_free_users_wait(guest, ada, policy, chat, db_session) -> None:  # noqa: F811
    policy()
    await spend(db_session, 0.6)
    await spend(db_session, 0.4, await user_id(db_session))

    for client in (guest, ada):
        refused = await ask(client)
        assert refused.status_code == 429 and refused.json()["detail"] == "free_capacity_reached"
        assert int(refused.headers["Retry-After"]) > 0
    assert chat.models == []


async def test_below_the_budget_everyone_chats(guest, policy, db_session) -> None:
    policy()
    await spend(db_session, 0.99)
    assert (await ask(guest)).status_code == 200


async def test_a_paying_user_is_never_affected_and_their_usage_does_not_count(guest, ada, policy, db_session) -> None:  # noqa: F811
    policy()
    await set_tier(db_session, "companion")
    await spend(db_session, 2, await user_id(db_session))  # over the shared $1, under their own allowance
    assert (await ask(guest)).status_code == 200

    await spend(db_session, 2)
    assert (await ask(guest)).status_code == 429
    assert (await ask(ada)).status_code == 200


async def test_a_crisis_disclosure_is_answered_even_then(guest, policy, chat, db_session) -> None:
    policy()
    await spend(db_session, 5)
    chat.crisis = True
    assert (await ask(guest)).status_code == 200


async def test_a_refused_message_is_not_saved(ada, policy, db_session) -> None:  # noqa: F811
    policy()
    session = (await ada.post("/api/sessions", json={})).json()["id"]
    await spend(db_session, 5)

    assert (await ask(ada, session_id=session)).status_code == 429

    assert (await ada.get(f"/api/sessions/{session}/messages")).json() == []


async def test_spending_ages_out_after_a_day(policy, db_session) -> None:
    await spend(db_session, 5)
    later = FreeTierPolicy(UsageRepository(db_session), settings(), now=lambda: datetime.now(timezone.utc) + timedelta(hours=25))
    await later.check_capacity(None)
    with pytest.raises(FreeCapacityReached):
        await policy().check_capacity(None)


@pytest.mark.parametrize("over", [{"free_daily_budget_usd": None}, {"fair_use_enabled": False}])
async def test_it_can_be_switched_off_for_development(policy, db_session, over) -> None:
    await spend(db_session, 500)
    await policy(**over).check_capacity(None)


async def test_a_budget_of_zero_closes_free_chat(policy) -> None:
    with pytest.raises(FreeCapacityReached):
        await policy(free_daily_budget_usd=0).check_capacity(None)
