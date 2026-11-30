"""Billing and tier gating through the real API (S4.1.2) on real Postgres."""

import json
import os
import time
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
from src.services.billing import signing
from src.services.providers.base import CompanionModelProvider, ProviderConfig

from src.services.email.mailer import _CONSOLE
from tests.integration.conftest import confirm_email

PASSWORD = "correct horse battery"
SECRET = SecretStr("whsec_integration")


class Provider(CompanionModelProvider):
    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        yield "ok"


class Resolver:
    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        uncensored = (requested_model_id or "").startswith("uncensored/")
        return Provider(), ProviderConfig(model="m"), uncensored


def make_settings(provider: str) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None, anthropic_api_key="x", database_url=os.environ["DATABASE_URL"],
        message_encryption_keys=os.environ["MESSAGE_ENCRYPTION_KEYS"],
        billing_provider=provider, billing_webhook_secret=SECRET,
    )


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.subscriptions')"))).scalar():
        pytest.skip("subscriptions table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_provider_resolver] = lambda: Resolver()
    app.dependency_overrides[get_settings] = lambda: make_settings("dev_stub")
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_provider_resolver, get_settings):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


def billing_off(app) -> None:  # noqa: ANN001
    app.dependency_overrides[get_settings] = lambda: make_settings("none")


async def signed_in(app, email: str = "ada@example.com") -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    await confirm_email(app, email)
    _CONSOLE.sent.clear()  # the welcome/verification email is not what these tests count
    return client


@pytest.fixture
async def ada(app) -> AsyncIterator[httpx.AsyncClient]:
    client = await signed_in(app)
    yield client
    await client.aclose()


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def tier(client: httpx.AsyncClient) -> str:
    return (await client.get("/api/auth/me")).json()["tier"]


async def subscribe(client: httpx.AsyncClient, plan: str) -> httpx.Response:
    return await client.post("/api/billing/checkout", json={"plan": plan}, headers=csrf(client))


async def post_webhook(client: httpx.AsyncClient, kind: str, ref: str, *, event_id: str | None = None,
                       sign_it: bool = True, ts: int | None = None, **extra: object) -> httpx.Response:
    body = json.dumps({"event_id": event_id or str(uuid.uuid4()), "kind": kind, "provider_ref": ref, **extra}).encode()
    stamp = int(time.time()) if ts is None else ts
    headers = {"X-Billing-Timestamp": str(stamp)}
    if sign_it:
        headers["X-Billing-Signature"] = signing.sign(SECRET, body, stamp)
    # Deliberately no cookies and no CSRF header: the processor is not a browser.
    async with httpx.AsyncClient(transport=client._transport, base_url="http://test") as processor:  # noqa: SLF001
        return await processor.post("/api/billing/webhook", content=body, headers=headers)


async def my_ref(db: AsyncSession) -> str:
    return (await db.execute(text("select provider_ref from subscriptions order by created_at desc limit 1"))).scalar_one()


# --- subscribing ----------------------------------------------------------------------------------------------------


async def test_billing_is_off_by_default_so_nobody_can_subscribe_and_nothing_is_gated(app, ada) -> None:
    billing_off(app)

    status = (await ada.get("/api/billing")).json()
    assert status["available"] is False and status["tier"] == "free" and len(status["plans"]) == 2
    refused = await subscribe(ada, "companion")
    assert refused.status_code == 503 and refused.json()["detail"] == "billing_unavailable"
    persona = await ada.post("/api/personas", json={"name": "Free persona"}, headers=csrf(ada))
    assert persona.status_code == 201, "no billing configured means no gating"


async def test_subscribing_raises_the_tier_and_the_plans_show_what_each_unlocks(app, ada) -> None:
    before = (await ada.get("/api/billing")).json()
    assert before["available"] is True and before["subscription"] is None
    assert [p["id"] for p in before["plans"]] == ["companion", "intimate"]
    assert "video" in before["plans"][1]["features"] and "video" not in before["plans"][0]["features"]

    response = await subscribe(ada, "companion")

    assert response.status_code == 200 and response.json() == {"status": "active", "redirect_url": None}
    assert await tier(ada) == "companion"
    after = (await ada.get("/api/billing")).json()
    assert after["tier"] == "companion" and after["subscription"]["plan"] == "companion"
    assert after["subscription"]["cancel_at_period_end"] is False and after["subscription"]["renews_at"]


async def test_checkout_refusals_and_protections(app, ada) -> None:
    assert (await subscribe(ada, "platinum")).status_code == 404
    assert (await ada.post("/api/billing/checkout", json={"plan": "companion"})).status_code == 403, "needs CSRF"
    assert (await ada.post("/api/billing/checkout", json={"plan": "companion", "tier": "intimate"}, headers=csrf(ada))).status_code == 422
    await subscribe(ada, "companion")
    again = await subscribe(ada, "intimate")
    assert again.status_code == 409 and again.json()["detail"] == "already_subscribed"
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/billing")).status_code == 401
        assert (await anon.post("/api/billing/checkout", json={"plan": "companion"})).status_code in (401, 403)


async def test_one_users_subscription_never_changes_anothers_tier(app, ada) -> None:
    await subscribe(ada, "intimate")
    bob = await signed_in(app, "bob@example.com")
    try:
        assert await tier(bob) == "free" and (await bob.get("/api/billing")).json()["subscription"] is None
    finally:
        await bob.aclose()


# --- webhooks -----------------------------------------------------------------------------------------------------


async def test_the_whole_lifecycle_arrives_by_signed_webhook(app, ada, db_session) -> None:
    await subscribe(ada, "intimate")
    ref = await my_ref(db_session)

    assert (await post_webhook(ada, "renewed", ref, amount_cents=1900)).json() == {"result": "applied"}
    assert await tier(ada) == "intimate"

    await post_webhook(ada, "payment_failed", ref)
    assert (await ada.get("/api/billing")).json()["subscription"]["status"] == "past_due"
    assert await tier(ada) == "intimate", "grace period: access continues"

    await post_webhook(ada, "cancelled", ref)
    assert (await ada.get("/api/billing")).json()["subscription"]["cancel_at_period_end"] is True
    assert await tier(ada) == "intimate"

    await post_webhook(ada, "chargeback", ref)
    assert await tier(ada) == "free" and (await ada.get("/api/billing")).json()["subscription"] is None


async def test_a_webhook_without_a_valid_signature_changes_nothing_and_says_nothing(app, ada, db_session) -> None:
    await subscribe(ada, "intimate")
    ref = await my_ref(db_session)

    unsigned = await post_webhook(ada, "chargeback", ref, sign_it=False)
    stale = await post_webhook(ada, "chargeback", ref, ts=int(time.time()) - 3600)

    for response in (unsigned, stale):
        assert response.status_code == 400 and response.json() == {"detail": "invalid_webhook"}
    assert await tier(ada) == "intimate", "an attacker cannot end, or grant, a subscription"


async def test_nobody_can_grant_themselves_a_tier_by_forging_an_activation(app, ada, db_session) -> None:
    started = await ada.post("/api/billing/checkout", json={"plan": "companion"}, headers=csrf(ada))
    assert started.status_code == 200
    await db_session.execute(text("update subscriptions set status = 'pending', current_period_end = null"))
    await db_session.execute(text("update users set tier = 'free'"))
    ref = await my_ref(db_session)

    forged = await post_webhook(ada, "activated", ref, sign_it=False, amount_cents=900)

    assert forged.status_code == 400 and await tier(ada) == "free"


async def test_a_redelivered_event_is_applied_once_and_an_early_one_is_retried(app, ada, db_session) -> None:
    await subscribe(ada, "companion")
    ref = await my_ref(db_session)

    first = await post_webhook(ada, "renewed", ref, event_id="evt-same")
    second = await post_webhook(ada, "renewed", ref, event_id="evt-same")
    early = await post_webhook(ada, "activated", "dev-sub-not-yet-created", event_id="evt-early")

    assert (first.json()["result"], second.json()["result"]) == ("applied", "duplicate")
    assert early.status_code == 404, "an error status makes the processor retry once the subscription exists"
    assert (await db_session.execute(text("select count(*) from billing_events where event_id = 'evt-early'"))).scalar() == 0


async def test_with_billing_off_every_webhook_is_refused(app, ada, db_session) -> None:
    await subscribe(ada, "companion")
    ref = await my_ref(db_session)
    billing_off(app)

    assert (await post_webhook(ada, "chargeback", ref)).status_code == 400


# --- tiers unlock things ---------------------------------------------------------------------------------------------


async def say(client: httpx.AsyncClient, text_: str, model_id: str | None = None) -> httpx.Response:
    body: dict = {"messages": [{"role": "user", "content": text_}]}
    if model_id:
        body["model_id"] = model_id
    return await client.post("/api/chat/stream", json=body, headers=csrf(client))


def needs(response: httpx.Response, tier_name: str) -> None:
    assert response.status_code == 403 and response.json()["detail"] == "upgrade_required"
    assert response.headers["X-Required-Tier"] == tier_name


async def test_a_free_user_is_asked_to_upgrade_for_media_video_and_the_18_plus_tier(app, ada) -> None:
    needs(await say(ada, "send me a picture of a red fox"), "companion")
    needs(await say(ada, "make a video of a red fox running"), "companion")  # media first, then video
    needs(await say(ada, "hello there friend", model_id="uncensored/dolphin"), "intimate")
    assert (await say(ada, "tell me a story please")).status_code == 200, "ordinary chat stays free"


async def test_the_first_character_is_free_and_more_and_intimate_mode_need_a_paid_tier(app, ada) -> None:
    assert (await ada.post("/api/personas", json={"name": "First"}, headers=csrf(ada))).status_code == 201
    needs(await ada.post("/api/personas", json={"name": "Mine"}, headers=csrf(ada)), "companion")
    companion = (await ada.get("/api/companions")).json()[0]
    needs(await ada.patch(f"/api/companions/{companion['id']}", json={"mode": "intimate"}, headers=csrf(ada)), "intimate")


async def test_the_companion_plan_unlocks_images_and_personas_but_not_video_or_the_18_plus_tier(app, ada) -> None:
    await subscribe(ada, "companion")

    assert (await ada.post("/api/personas", json={"name": "Mine"}, headers=csrf(ada))).status_code == 201
    assert (await say(ada, "send me a picture of a red fox")).status_code == 200
    video = await say(ada, "make a video of a red fox running")
    assert video.status_code == 403 and video.headers["X-Required-Tier"] == "intimate"
    needs(await say(ada, "hello there friend", model_id="uncensored/dolphin"), "intimate")


async def test_the_intimate_plan_unlocks_everything_the_tier_covers_and_the_age_check_still_applies(app, ada) -> None:
    await subscribe(ada, "intimate")

    assert (await say(ada, "make a video of a red fox running")).status_code == 200
    adult = await say(ada, "hello there friend", model_id="uncensored/dolphin")
    assert adult.status_code == 403 and adult.json()["detail"] == "age_verification_required", (
        "paying is not proof of age: the tier check passed, the age check still stands"
    )


async def test_a_lapsed_subscription_loses_what_it_unlocked(app, ada, db_session) -> None:
    await subscribe(ada, "companion")
    assert (await say(ada, "send me a picture of a red fox")).status_code == 200
    ref = await my_ref(db_session)

    await post_webhook(ada, "expired", ref)

    needs(await say(ada, "send me a picture of a red fox"), "companion")


async def test_anonymous_visitors_are_treated_as_free_and_crisis_messages_are_never_gated(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        needs(await say(anon, "send me a picture of a red fox"), "companion")
        crisis = await say(anon, "I want to die")
        assert crisis.status_code == 200 and '"type":"crisis"' in crisis.text, "safety is never behind a paywall"


async def test_with_billing_off_the_same_requests_are_not_gated(app, ada) -> None:
    billing_off(app)

    assert (await say(ada, "send me a picture of a red fox")).status_code == 200


# --- S4.1.3: cancel in one request, receipts, the descriptor, billing history ---------------------------------------



@pytest.fixture(autouse=True)
def clear_inbox() -> None:
    _CONSOLE.sent.clear()


async def cancel(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/api/billing/cancel", headers=csrf(client))


async def test_cancelling_is_one_request_and_the_user_keeps_what_they_paid_for(app, ada) -> None:
    await subscribe(ada, "intimate")

    response = await cancel(ada)

    assert response.status_code == 200
    body = response.json()
    assert body["subscription"]["cancel_at_period_end"] is True and body["subscription"]["renews_at"]
    assert body["tier"] == "intimate" and await tier(ada) == "intimate", "access continues until the paid period ends"
    assert (await cancel(ada)).status_code == 200, "idempotent: pressing it twice is harmless"


async def test_a_cancelled_subscription_can_be_resumed_before_it_ends(app, ada) -> None:
    await subscribe(ada, "companion")
    await cancel(ada)

    response = await ada.post("/api/billing/resume", headers=csrf(ada))

    assert response.status_code == 200 and response.json()["subscription"]["cancel_at_period_end"] is False
    assert (await ada.post("/api/billing/resume", headers=csrf(ada))).status_code == 404, "nothing left to undo"


async def test_cancelling_needs_a_subscription_a_login_and_csrf(app, ada) -> None:
    assert (await cancel(ada)).status_code == 404 and (await cancel(ada)).json()["detail"] == "no_subscription"
    await subscribe(ada, "companion")
    assert (await ada.post("/api/billing/cancel")).status_code == 403, "needs CSRF"
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.post("/api/billing/cancel")).status_code in (401, 403)


async def test_one_user_cannot_cancel_anothers_subscription(app, ada) -> None:
    await subscribe(ada, "companion")
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await cancel(bob)).status_code == 404
    finally:
        await bob.aclose()
    assert (await ada.get("/api/billing")).json()["subscription"]["cancel_at_period_end"] is False


async def test_a_charge_creates_an_invoice_and_emails_a_receipt_with_the_descriptor(app, ada, db_session) -> None:
    await subscribe(ada, "companion")

    [(to, subject, body)] = _CONSOLE.sent
    assert to == "ada@example.com" and "USD 9.00" in subject
    assert "AICOMPANION*MEMBERSHIP" in body and "Cancel subscription" in body
    row = (await db_session.execute(text("select amount_cents, currency, descriptor, status, receipt_sent_at is not null from invoices"))).one()
    assert tuple(row) == (900, "USD", "AICOMPANION*MEMBERSHIP", "paid", True)


async def test_every_renewal_is_invoiced_and_receipted_once_even_if_redelivered(app, ada, db_session) -> None:
    await subscribe(ada, "intimate")
    ref = await my_ref(db_session)

    await post_webhook(ada, "renewed", ref, event_id="evt-A", amount_cents=1900)
    await post_webhook(ada, "renewed", ref, event_id="evt-A", amount_cents=1900)
    await post_webhook(ada, "renewed", ref, event_id="evt-B", amount_cents=1900)

    assert (await db_session.execute(text("select count(*) from invoices"))).scalar() == 3
    assert len(_CONSOLE.sent) == 3, "checkout + two distinct renewals; the redelivery sent nothing"


async def test_the_billing_history_shows_each_charge_and_what_it_appeared_as(app, ada, db_session) -> None:
    await subscribe(ada, "companion")
    await post_webhook(ada, "renewed", await my_ref(db_session), amount_cents=900)

    history = (await ada.get("/api/billing/invoices")).json()

    assert len(history) == 2 and all(h["descriptor"] == "AICOMPANION*MEMBERSHIP" and h["amount_cents"] == 900 for h in history)
    assert (await ada.get("/api/billing")).json()["descriptor"] == "AICOMPANION*MEMBERSHIP"


async def test_billing_history_is_private(app, ada) -> None:
    await subscribe(ada, "companion")
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await bob.get("/api/billing/invoices")).json() == []
    finally:
        await bob.aclose()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/billing/invoices")).status_code == 401


async def test_a_chargeback_marks_the_charge_disputed(app, ada, db_session) -> None:
    await subscribe(ada, "intimate")

    await post_webhook(ada, "chargeback", await my_ref(db_session))

    assert (await db_session.execute(text("select status from invoices"))).scalar() == "disputed"


async def test_invoices_and_subscriptions_survive_deleting_the_account(app, ada, db_session) -> None:
    """Financial records outlive the account (tax, chargeback defence); only the link to the person goes."""
    await subscribe(ada, "companion")

    await db_session.execute(text("delete from users"))

    assert (await db_session.execute(text("select count(*), count(user_id) from invoices"))).one() == (1, 0)
    assert (await db_session.execute(text("select count(*), count(user_id) from subscriptions"))).one() == (1, 0)


async def test_a_duplicate_charge_reference_cannot_create_a_second_invoice(app, ada, db_session) -> None:
    from sqlalchemy.exc import IntegrityError

    await subscribe(ada, "companion")
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await db_session.execute(text(
                "insert into invoices (id, plan, amount_cents, currency, descriptor, charge_ref) "
                "select gen_random_uuid(), plan, amount_cents, currency, descriptor, charge_ref from invoices"
            ))
