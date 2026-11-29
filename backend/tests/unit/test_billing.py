"""Subscriptions (S4.1.2): webhook signing, what a tier unlocks, and the subscription lifecycle."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from src.config import Plan, Settings
from src.models.billing import BillingEvent, CheckoutStart, SubscriptionRecord, SubscriptionStatus
from tests.conftest import TEST_ENCRYPTION_KEY
from src.services.billing import signing
from src.services.billing.base import BillingUnavailableError, WebhookVerificationError
from src.services.billing.entitlements import Entitlements, UpgradeRequiredError
from src.services.billing.providers import DevStubProvider, NoProvider, build_billing_provider
from src.services.billing.service import (
    AlreadySubscribedError, BillingService, PlanNotFoundError, UnknownSubscriptionError,
)

SECRET = SecretStr("whsec_test_secret")
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
ADA = uuid.uuid4()


def settings(**over: object) -> Settings:
    base = dict(anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x", message_encryption_keys=TEST_ENCRYPTION_KEY,
                billing_provider="dev_stub", billing_webhook_secret=SECRET)
    return Settings(_env_file=None, **(base | over))  # type: ignore[arg-type]


# --- webhook signatures ---------------------------------------------------------------------------------------------


def signed(body: bytes, ts: int | None = None, secret: SecretStr = SECRET) -> dict[str, str]:
    ts = int(NOW.timestamp()) if ts is None else ts
    return {"X-Billing-Signature": signing.sign(secret, body, ts), "X-Billing-Timestamp": str(ts)}


def test_a_correctly_signed_fresh_webhook_verifies() -> None:
    body = b'{"x":1}'
    signing.verify(SECRET, signed(body), body, now=NOW.timestamp())


@pytest.mark.parametrize(
    ("mutate", "why"),
    [
        (lambda h, b: (h, b'{"x":2}'), "body tampered"),
        (lambda h, b: ({**h, "X-Billing-Signature": "sha256=" + "0" * 64}, b), "wrong signature"),
        (lambda h, b: ({k: v for k, v in h.items() if k != "X-Billing-Signature"}, b), "no signature"),
        (lambda h, b: ({k: v for k, v in h.items() if k != "X-Billing-Timestamp"}, b), "no timestamp"),
        (lambda h, b: ({**h, "X-Billing-Timestamp": "soon"}, b), "malformed timestamp"),
        (lambda h, b: (signed(b, ts=int(NOW.timestamp()) - 3600), b), "stale (a replayed capture)"),
        (lambda h, b: (signed(b, ts=int(NOW.timestamp()) + 3600), b), "from the future"),
        (lambda h, b: (signed(b, secret=SecretStr("someone-elses-secret")), b), "signed with another secret"),
    ],
)
def test_anything_not_authentic_is_rejected(mutate, why: str) -> None:  # noqa: ANN001
    body = b'{"x":1}'
    headers, new_body = mutate(signed(body), body)

    with pytest.raises(WebhookVerificationError):
        signing.verify(SECRET, headers, new_body, now=NOW.timestamp())


def test_with_no_secret_configured_nothing_is_ever_authentic() -> None:
    body = b"{}"
    for secret in (None, SecretStr("")):
        with pytest.raises(WebhookVerificationError):
            signing.verify(secret, signed(body), body, now=NOW.timestamp())


def test_header_names_are_case_insensitive() -> None:
    body = b"{}"
    headers = {k.lower(): v for k, v in signed(body).items()}
    signing.verify(SECRET, headers, body, now=NOW.timestamp())


# --- providers ------------------------------------------------------------------------------------------------------


def test_the_default_is_no_provider_and_a_name_picks_the_stub() -> None:
    assert isinstance(build_billing_provider(settings(billing_provider="none")), NoProvider)
    assert isinstance(build_billing_provider(settings()), DevStubProvider)


async def test_no_provider_cannot_take_payment_or_accept_a_webhook() -> None:
    provider = NoProvider()
    with pytest.raises(BillingUnavailableError):
        await provider.create_checkout(ADA, "companion", Plan(name="x", price_cents=1))
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(signed(b"{}"), b"{}")
    assert provider.available is False


def test_the_stub_decodes_a_signed_event_and_refuses_garbage() -> None:
    provider = DevStubProvider(settings())
    body = json.dumps({"event_id": "e1", "kind": "renewed", "provider_ref": "r1", "amount_cents": 900}).encode()
    event = provider.parse_webhook(signed(body, ts=int(datetime.now(timezone.utc).timestamp())), body)
    assert (event.kind, event.provider_ref, event.amount_cents) == ("renewed", "r1", 900)

    junk = b'{"kind": "gift-me-a-tier"}'
    with pytest.raises(WebhookVerificationError):
        provider.parse_webhook(signed(junk, ts=int(datetime.now(timezone.utc).timestamp())), junk)


# --- what a tier unlocks --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "feature", "allowed"),
    [
        ("free", "media", False), ("free", "persona_authoring", False), ("free", "uncensored", False),
        ("companion", "media", True), ("companion", "persona_authoring", True),
        ("companion", "video", False), ("companion", "uncensored", False),
        ("intimate", "media", True), ("intimate", "video", True), ("intimate", "uncensored", True),
        ("mystery", "media", False),
    ],
)
def test_the_tier_matrix(tier: str, feature: str, allowed: bool) -> None:
    assert Entitlements.allows(tier, feature) is allowed


def test_a_refused_feature_names_the_cheapest_tier_that_has_it() -> None:
    gate = Entitlements(settings())

    with pytest.raises(UpgradeRequiredError) as media:
        gate.require("free", "media")
    with pytest.raises(UpgradeRequiredError) as video:
        gate.require("companion", "video")

    assert media.value.needed_tier == "companion" and video.value.needed_tier == "intimate"
    gate.require("intimate", "video")


def test_with_no_billing_configured_nothing_is_gated() -> None:
    """Nobody can subscribe, so gating would only lock everyone out of everything."""
    gate = Entitlements(settings(billing_provider="none"))

    assert gate.enforced is False
    gate.require("free", "uncensored")


# --- the lifecycle ---------------------------------------------------------------------------------------------------


class FakeSubs:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, SubscriptionRecord] = {}
        self.tiers: dict[uuid.UUID, str] = {}
        self.seen: set[str] = set()

    async def add(self, *, user_id, plan, status, provider, provider_ref, current_period_end=None):  # noqa: ANN001, ANN201
        rec = SubscriptionRecord(
            id=uuid.uuid4(), user_id=user_id, plan=plan, status=status, provider=provider, provider_ref=provider_ref,
            current_period_end=current_period_end, cancel_at_period_end=False, created_at=NOW, updated_at=NOW,
        )
        self.rows[rec.id] = rec
        return rec

    async def get_by_ref(self, provider, provider_ref):  # noqa: ANN001, ANN201
        return next((r for r in self.rows.values() if (r.provider, r.provider_ref) == (provider, provider_ref)), None)

    async def current_for_user(self, user_id):  # noqa: ANN001, ANN201
        live = [r for r in self.rows.values() if r.user_id == user_id and r.status is not SubscriptionStatus.EXPIRED]
        return live[-1] if live else None

    async def update(self, sid, **changes):  # noqa: ANN001, ANN003, ANN201
        self.rows[sid] = self.rows[sid].model_copy(update=changes)
        return self.rows[sid]

    async def list_period_ended(self, now):  # noqa: ANN001, ANN201
        return [r for r in self.rows.values() if r.status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE)
                and r.current_period_end and r.current_period_end < now]

    async def set_user_tier(self, user_id, tier):  # noqa: ANN001, ANN201
        self.tiers[user_id] = tier

    async def mark_event_seen(self, provider, event_id):  # noqa: ANN001, ANN201
        if event_id in self.seen:
            return False
        self.seen.add(event_id)
        return True


class Clock:
    def __init__(self) -> None:
        self.t = NOW

    def __call__(self) -> datetime:
        return self.t


class Provider(DevStubProvider):
    """The stub, optionally behaving like a hosted checkout that has not been paid yet."""

    def __init__(self, cfg: Settings, *, paid: bool = True) -> None:
        super().__init__(cfg)
        self.paid, self.counter = paid, 0

    async def create_checkout(self, user_id, plan_id, plan):  # noqa: ANN001, ANN201
        self.counter += 1
        return CheckoutStart(ref=f"ref-{self.counter}", redirect_url=None if self.paid else "https://pay.example/x", paid=self.paid)


class Commits:
    n = 0

    async def __call__(self) -> None:
        self.n += 1


def build(paid: bool = True, **over: object):  # noqa: ANN201
    cfg, subs, clock, commits = settings(**over), FakeSubs(), Clock(), Commits()
    service = BillingService(subs, Provider(cfg, paid=paid), cfg, commits, now=clock)  # type: ignore[arg-type]
    return service, subs, clock, cfg


async def hook(service: BillingService, cfg: Settings, kind: str, ref: str, event_id: str | None = None, **extra: object) -> str:
    body = json.dumps({"event_id": event_id or str(uuid.uuid4()), "kind": kind, "provider_ref": ref, **extra}).encode()
    return await service.handle_webhook(signed(body, ts=int(datetime.now(timezone.utc).timestamp())), body)


async def test_paying_at_once_activates_the_plan_and_raises_the_tier() -> None:
    service, subs, _, _ = build(paid=True)

    state, url = await service.subscribe(ADA, "companion")

    assert (state, url) == (SubscriptionStatus.ACTIVE, None)
    assert subs.tiers[ADA] == "companion"
    status = await service.status(ADA)
    assert status.tier == "companion" and status.subscription is not None
    assert status.subscription.renews_at == NOW + timedelta(days=30) and status.available


async def test_a_hosted_checkout_stays_pending_and_gives_no_access_until_the_processor_says_paid() -> None:
    service, subs, _, cfg = build(paid=False)

    state, url = await service.subscribe(ADA, "intimate")

    assert (state, url) == (SubscriptionStatus.PENDING, "https://pay.example/x")
    assert subs.tiers[ADA] == "free", "an unpaid checkout unlocks nothing"
    assert (await service.status(ADA)).subscription is None

    assert await hook(service, cfg, "activated", "ref-1", amount_cents=1900) == "applied"
    assert subs.tiers[ADA] == "intimate" and (await service.status(ADA)).tier == "intimate"


async def test_unknown_plans_unavailable_billing_and_double_subscribing_are_refused() -> None:
    service, _, _, cfg = build()
    with pytest.raises(PlanNotFoundError):
        await service.subscribe(ADA, "platinum")
    await service.subscribe(ADA, "companion")
    with pytest.raises(AlreadySubscribedError):
        await service.subscribe(ADA, "intimate")

    off = BillingService(FakeSubs(), NoProvider(), settings(billing_provider="none"), Commits(), now=Clock())  # type: ignore[arg-type]
    with pytest.raises(BillingUnavailableError):
        await off.subscribe(ADA, "companion")
    assert (await off.status(ADA)).available is False


async def test_an_abandoned_checkout_is_replaced_not_left_behind() -> None:
    service, subs, _, _ = build(paid=False)
    await service.subscribe(ADA, "companion")

    await service.subscribe(ADA, "intimate")

    live = [r for r in subs.rows.values() if r.status is not SubscriptionStatus.EXPIRED]
    assert [r.plan for r in live] == ["intimate"]


async def test_renewal_extends_the_period_and_a_failed_renewal_keeps_access_for_the_grace_period() -> None:
    service, subs, clock, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "renewed", ref, period_end=(NOW + timedelta(days=60)).isoformat())
    assert (await service.status(ADA)).subscription.renews_at == NOW + timedelta(days=60)  # type: ignore[union-attr]

    await hook(service, cfg, "payment_failed", ref)
    status = await service.status(ADA)
    assert status.subscription.status is SubscriptionStatus.PAST_DUE and status.tier == "companion", "grace: still paid"  # type: ignore[union-attr]


async def test_a_cancelled_subscription_keeps_its_access_until_the_period_ends_then_lapses() -> None:
    service, subs, clock, cfg = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "cancelled", ref)
    assert (await service.status(ADA)).tier == "intimate", "paid for, so still theirs"
    assert (await service.status(ADA)).subscription.cancel_at_period_end is True  # type: ignore[union-attr]

    clock.t = NOW + timedelta(days=30, minutes=1)
    status = await service.status(ADA)

    assert status.tier == "free" and status.subscription is None and subs.tiers[ADA] == "free"


async def test_a_subscription_whose_renewal_never_arrives_cannot_give_free_access_forever() -> None:
    service, subs, clock, _ = build(past_due_grace_days=3)
    await service.subscribe(ADA, "companion")

    clock.t = NOW + timedelta(days=30, hours=1)  # just past the period: the renewal webhook may be late
    assert (await service.status(ADA)).tier == "companion"

    clock.t = NOW + timedelta(days=34)  # past the grace period too
    assert (await service.status(ADA)).tier == "free"


async def test_a_chargeback_ends_access_at_once() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref

    await hook(service, cfg, "chargeback", ref)

    assert (await service.status(ADA)).tier == "free" and subs.tiers[ADA] == "free"


async def test_a_redelivered_webhook_changes_nothing_the_second_time() -> None:
    service, subs, _, cfg = build()
    await service.subscribe(ADA, "companion")
    ref = next(iter(subs.rows.values())).provider_ref

    first = await hook(service, cfg, "chargeback", ref, event_id="evt-1")
    subs.rows = {k: v.model_copy(update={"status": SubscriptionStatus.ACTIVE}) for k, v in subs.rows.items()}  # state restored
    second = await hook(service, cfg, "chargeback", ref, event_id="evt-1")

    assert (first, second) == ("applied", "duplicate")
    assert next(iter(subs.rows.values())).status is SubscriptionStatus.ACTIVE, "the duplicate was not applied"


async def test_an_unsigned_webhook_changes_nothing() -> None:
    service, subs, _, _ = build()
    await service.subscribe(ADA, "intimate")
    ref = next(iter(subs.rows.values())).provider_ref
    body = json.dumps({"event_id": "evil", "kind": "chargeback", "provider_ref": ref}).encode()

    with pytest.raises(WebhookVerificationError):
        await service.handle_webhook({}, body)
    with pytest.raises(WebhookVerificationError):
        await service.handle_webhook({"X-Billing-Signature": "sha256=00", "X-Billing-Timestamp": "1"}, body)

    assert (await service.status(ADA)).tier == "intimate" and "evil" not in subs.seen


async def test_a_signed_webhook_about_an_unknown_subscription_is_refused_so_the_processor_retries() -> None:
    service, subs, _, cfg = build()

    with pytest.raises(UnknownSubscriptionError):
        await hook(service, cfg, "activated", "no-such-ref", event_id="e-early")

    assert "e-early" not in subs.seen, "not marked handled, so the redelivery is applied"


async def test_the_sweep_ends_every_lapsed_subscription() -> None:
    service, subs, clock, _ = build()
    other = uuid.uuid4()
    await service.subscribe(ADA, "companion")
    await service.subscribe(other, "intimate")
    clock.t = NOW + timedelta(days=40)

    ended = await service.sweep_expired()

    assert ended == 2 and subs.tiers[ADA] == subs.tiers[other] == "free"


async def test_the_plans_are_listed_cheapest_first_with_what_they_unlock() -> None:
    service, _, _, _ = build()

    plans = service.plans()

    assert [p.id for p in plans] == ["companion", "intimate"]
    assert (plans[0].price_cents, plans[1].price_cents) == (900, 1900)
    assert "video" not in plans[0].features and "video" in plans[1].features and "uncensored" in plans[1].features
