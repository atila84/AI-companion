"""Integration tests for age verification and the 18+ gate (S3.1.1) on real Postgres.

The acceptance criterion: the intimate tier is unreachable without a verified record, by API as
well as UI. So these tests try every way in: switching a companion to intimate mode, picking an
uncensored model on stateless chat, on saved chat, as an anonymous user, and by leaving a
companion in intimate mode from before verification existed.
"""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_age_verification_service, get_chat_service, get_provider_resolver
from src.db import get_session
from src.models.age_verification import VerificationStart, VerificationStatus
from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.personas.base import PersonaConfig
from src.repositories.age_verification_repository import AgeVerificationRepository
from src.services.age_verification.base import AgeVerificationUnavailableError
from src.services.age_verification.providers import DevStubProvider, NoProvider
from src.services.age_verification.service import AgeVerificationService
from src.services.providers.base import CompanionModelProvider, ProviderConfig

PASSWORD = "correct horse battery"


class RecordingProvider(CompanionModelProvider):
    def __init__(self) -> None:
        self.calls = 0

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        self.calls += 1
        yield "hello"


class Resolver:
    """Routes by explicit model id: `uncensored/x` is uncensored, anything else is not."""

    def __init__(self, provider: RecordingProvider) -> None:
        self.provider = provider

    def resolve(self, requested_model_id: str | None, persona: PersonaConfig):  # noqa: ANN201
        uncensored = (requested_model_id or "").startswith("uncensored/") or persona.mode == "intimate"
        return self.provider, ProviderConfig(model="m"), uncensored


class PendingThenVerified:
    """A vendor that needs a redirect and decides later."""

    name = "pending_vendor"
    available = True

    def __init__(self) -> None:
        self.outcome = VerificationStatus.PENDING

    async def start(self, user_id: uuid.UUID) -> VerificationStart:
        return VerificationStart(ref=f"ref-{user_id}", redirect_url="https://vendor.example/verify", status=VerificationStatus.PENDING)

    async def check(self, ref: str) -> VerificationStatus:
        return self.outcome


@pytest.fixture
async def provider() -> RecordingProvider:
    return RecordingProvider()


@pytest.fixture
async def app(db_session: AsyncSession, provider: RecordingProvider):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    if not (await db_session.execute(text("SELECT to_regclass('public.age_verifications')"))).scalar():
        pytest.skip("age_verifications table missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_provider_resolver] = lambda: Resolver(provider)
    use_provider(app, db_session, NoProvider())
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (get_session, get_provider_resolver, get_age_verification_service, get_chat_service):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


def use_provider(app, db: AsyncSession, vendor) -> None:  # noqa: ANN001
    async def commit() -> None:
        await db.commit()

    app.dependency_overrides[get_age_verification_service] = lambda: AgeVerificationService(
        AgeVerificationRepository(db), vendor, commit
    )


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


async def companion(client: httpx.AsyncClient) -> dict:
    return (await client.get("/api/companions")).json()[0]


async def set_mode(client: httpx.AsyncClient, mode: str) -> httpx.Response:
    return await client.patch(f"/api/companions/{(await companion(client))['id']}", json={"mode": mode}, headers=csrf(client))


async def chat(client: httpx.AsyncClient, model_id: str | None = None, session_id: str | None = None) -> httpx.Response:
    body: dict = {"messages": [{"role": "user", "content": "hello there"}]}
    if model_id:
        body["model_id"] = model_id
    if session_id:
        body["session_id"] = session_id
    return await client.post("/api/chat/stream", json=body, headers=csrf(client))


async def verify(app, db: AsyncSession, client: httpx.AsyncClient) -> None:
    use_provider(app, db, DevStubProvider())
    assert (await client.post("/api/age-verification", headers=csrf(client))).json()["state"] == "verified"


# --- with no provider configured the tier is closed to everyone ------------------------------------


async def test_with_no_provider_nobody_can_verify_and_the_tier_stays_closed(ada) -> None:
    assert (await ada.get("/api/age-verification")).json() == {"state": "unavailable", "redirect_url": None}
    started = await ada.post("/api/age-verification", headers=csrf(ada))
    assert started.status_code == 503 and started.json()["detail"] == "age_verification_unavailable"
    assert (await set_mode(ada, "intimate")).status_code == 403


# --- every way into the tier ---------------------------------------------------------------------


async def test_switching_to_intimate_mode_needs_verification(app, db_session, ada) -> None:
    refused = await set_mode(ada, "intimate")
    assert refused.status_code == 403 and refused.json()["detail"] == "age_verification_required"
    assert (await companion(ada))["mode"] == "companionship"

    await verify(app, db_session, ada)

    assert (await set_mode(ada, "intimate")).status_code == 200
    assert (await companion(ada))["mode"] == "intimate"


async def test_an_uncensored_model_on_stateless_chat_needs_verification(app, db_session, ada, provider) -> None:
    refused = await chat(ada, model_id="uncensored/dolphin")
    assert refused.status_code == 403 and refused.json()["detail"] == "age_verification_required"
    assert provider.calls == 0, "the model was never called"

    await verify(app, db_session, ada)

    allowed = await chat(ada, model_id="uncensored/dolphin")
    assert allowed.status_code == 200 and '"type":"token"' in allowed.text and provider.calls == 1


async def test_an_uncensored_model_on_saved_chat_is_refused_before_the_message_is_saved(app, db_session, ada, provider) -> None:
    session = (await ada.post("/api/sessions", json={}, headers=csrf(ada))).json()["id"]

    refused = await chat(ada, model_id="uncensored/dolphin", session_id=session)

    assert refused.status_code == 403
    assert (await ada.get(f"/api/sessions/{session}/messages")).json() == [], "a refused request leaves no trace"


async def test_an_anonymous_visitor_cannot_use_an_uncensored_model(app, provider) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        response = await chat(anon, model_id="uncensored/dolphin")

    assert response.status_code == 401 and provider.calls == 0


async def test_ordinary_chat_needs_no_verification(ada, provider) -> None:
    response = await chat(ada)
    assert response.status_code == 200 and provider.calls == 1


async def test_a_companion_left_in_intimate_mode_without_verification_is_played_as_companionship(app, db_session, ada, provider) -> None:
    """Data from before verification existed, or a revoked check: the stored mode stays, but chat falls back."""
    await companion(ada)  # companions are created lazily, so make sure it exists first
    await db_session.execute(text("update companions set mode = 'intimate'"))
    seen: list[PersonaConfig] = []

    class Spy(Resolver):
        def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
            seen.append(persona)
            return self.provider, ProviderConfig(model="m"), False

    app.dependency_overrides[get_provider_resolver] = lambda: Spy(provider)

    response = await chat(ada)

    assert response.status_code == 200
    assert seen and all(p.mode == "companionship" for p in seen)
    assert (await companion(ada))["mode"] == "intimate", "only the effective mode changed"

    await verify(app, db_session, ada)
    seen.clear()
    assert (await chat(ada)).status_code == 200 and seen[-1].mode == "intimate"


# --- the verification flow -------------------------------------------------------------------------


async def test_verification_is_remembered_and_belongs_to_one_user(app, db_session, ada) -> None:
    use_provider(app, db_session, DevStubProvider())
    assert (await ada.get("/api/age-verification")).json()["state"] == "none"

    await ada.post("/api/age-verification", headers=csrf(ada))
    again = await ada.post("/api/age-verification", headers=csrf(ada))

    assert (await ada.get("/api/age-verification")).json()["state"] == "verified"
    assert again.json()["state"] == "verified"
    assert (await db_session.execute(text("select count(*) from age_verifications"))).scalar() == 1, "no second check"
    bob = await signed_in(app, "bob@example.com")
    try:
        assert (await bob.get("/api/age-verification")).json()["state"] == "none"
        assert (await set_mode(bob, "intimate")).status_code == 403
    finally:
        await bob.aclose()


async def test_a_vendor_that_decides_later_is_polled_until_it_does(app, db_session, ada) -> None:
    vendor = PendingThenVerified()
    use_provider(app, db_session, vendor)

    started = (await ada.post("/api/age-verification", headers=csrf(ada))).json()
    assert started == {"state": "pending", "redirect_url": "https://vendor.example/verify"}
    assert (await set_mode(ada, "intimate")).status_code == 403, "pending is not verified"
    assert (await ada.get("/api/age-verification")).json()["state"] == "pending"

    vendor.outcome = VerificationStatus.VERIFIED
    assert (await ada.get("/api/age-verification")).json()["state"] == "verified"
    assert (await set_mode(ada, "intimate")).status_code == 200


async def test_a_failed_check_does_not_open_the_tier_and_can_be_retried(app, db_session, ada) -> None:
    vendor = PendingThenVerified()
    use_provider(app, db_session, vendor)
    await ada.post("/api/age-verification", headers=csrf(ada))

    vendor.outcome = VerificationStatus.FAILED
    assert (await ada.get("/api/age-verification")).json()["state"] == "failed"
    assert (await set_mode(ada, "intimate")).status_code == 403

    vendor.outcome = VerificationStatus.VERIFIED  # a second attempt would be a new vendor ref; here we just flip it
    await db_session.execute(text("delete from age_verifications"))
    use_provider(app, db_session, DevStubProvider())
    await ada.post("/api/age-verification", headers=csrf(ada))
    assert (await set_mode(ada, "intimate")).status_code == 200


async def test_the_endpoints_need_a_login_and_csrf(app, ada) -> None:
    assert (await ada.post("/api/age-verification")).status_code == 403
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        assert (await anon.get("/api/age-verification")).status_code == 401


# --- what is stored ----------------------------------------------------------------------------------


async def test_only_the_outcome_is_stored_never_identity_data(app, db_session, ada) -> None:
    columns = (
        await db_session.execute(
            text("select column_name from information_schema.columns where table_name = 'age_verifications'")
        )
    ).scalars().all()

    assert set(columns) == {"id", "user_id", "vendor", "vendor_ref", "status", "created_at", "verified_at"}, (
        "any new column here must be justified: no document, selfie, date of birth or name may be stored"
    )


async def test_deleting_a_user_deletes_their_verification_records(app, db_session, ada) -> None:
    await verify(app, db_session, ada)
    await db_session.execute(text("delete from users"))
    assert (await db_session.execute(text("select count(*) from age_verifications"))).scalar() == 0


async def test_the_unconfigured_provider_refuses_to_start_a_check() -> None:
    with pytest.raises(AgeVerificationUnavailableError):
        await NoProvider().start(uuid.uuid4())


async def test_verify_once_it_is_remembered_across_logins_and_devices(app, db_session, ada) -> None:
    """S3.1.2: the record belongs to the account, not the browser session."""
    await verify(app, db_session, ada)
    await ada.post("/api/auth/logout", headers=csrf(ada))
    assert (await ada.get("/api/age-verification")).status_code == 401, "signed out"

    other_device = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        await other_device.post("/api/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
        assert (await other_device.get("/api/age-verification")).json()["state"] == "verified"
        assert (await set_mode(other_device, "intimate")).status_code == 200, "no second check is asked for"
    finally:
        await other_device.aclose()
    assert (await db_session.execute(text("select count(*) from age_verifications"))).scalar() == 1


# --- safety outranks the age gate -----------------------------------------------------------------------------


@pytest.mark.parametrize("message", ["I want to die", "I'm going to end my life tonight", "I wish I could just disappear"])
async def test_a_crisis_message_gets_resources_even_when_an_uncensored_model_is_selected_and_the_user_is_unverified(
    app, ada, provider, message: str
) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        for client in (anon, ada):
            response = await client.post(
                "/api/chat/stream",
                json={"model_id": "uncensored/dolphin", "messages": [{"role": "user", "content": message}]},
                headers=csrf(client),
            )
            assert response.status_code == 200, "never a 401/403 wall in front of a person in distress"
            assert '"type":"crisis"' in response.text and "988" in response.text

    assert provider.calls == 0, "and the unverified user still never reached the uncensored model"


async def test_a_milder_disclosure_gets_resources_and_then_is_declined_only_for_the_model(app, provider) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        response = await anon.post(
            "/api/chat/stream",
            json={"model_id": "uncensored/dolphin", "messages": [{"role": "user", "content": "I wish I could disappear"}]},
        )

    assert response.text.index('"type":"crisis"') < response.text.index("age_verification_required")
    assert provider.calls == 0


async def test_an_ordinary_message_to_an_uncensored_model_is_still_refused_without_verification(app, ada) -> None:
    refused = await chat(ada, model_id="uncensored/dolphin")
    assert refused.status_code == 403


# --- defaults split by verification (S8.3) ---------------------------------------------------------


@pytest.fixture
def adult_default(app, provider: RecordingProvider) -> list[str | None]:
    """Settings with a local uncensored adult default, and a resolver that records the model each turn asked for."""
    from src.config import get_settings

    settings = get_settings().model_copy(
        update={"adult_default_model_id": "ollama/dolphin-llama3", "ollama_base_url": "http://127.0.0.1:9"}
    )
    asked: list[str | None] = []

    class Recording(Resolver):
        def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
            asked.append(requested_model_id)
            return super().resolve(requested_model_id, persona)

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_provider_resolver] = lambda: Recording(provider)
    yield asked
    app.dependency_overrides.pop(get_settings, None)


async def test_only_a_verified_adult_gets_the_adult_default(app, db_session, ada, adult_default) -> None:
    """AC (S8.3): verified adults default to the free uncensored model, everyone else to the ordinary default."""
    from src.config import get_settings

    default = get_settings().default_model_id
    assert (await chat(ada)).status_code == 200 and adult_default[-1] is None, "unverified: nothing filled in"
    assert (await ada.get("/api/models/defaults")).json() == {
        "model_id": default, "image_model_id": get_settings().default_image_model_id,
        "video_model_id": get_settings().default_video_model_id, "adult": False,
    }

    await verify(app, db_session, ada)
    assert (await chat(ada)).status_code == 200 and adult_default[-1] == "ollama/dolphin-llama3"
    body = (await ada.get("/api/models/defaults")).json()
    assert body["model_id"] == "ollama/dolphin-llama3" and body["adult"] is True
    assert (await chat(ada, model_id="claude/claude-opus-5")).status_code == 200
    assert adult_default[-1] == "claude/claude-opus-5", "an explicit choice always wins"


async def test_a_guest_is_never_given_the_adult_default(app, adult_default) -> None:
    guest = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    assert (await chat(guest)).status_code == 200 and adult_default[-1] is None
    assert (await guest.get("/api/models/defaults")).json()["adult"] is False
    await guest.aclose()


async def test_a_verified_adult_whose_tier_lacks_the_18_plus_tier_keeps_the_ordinary_default(
    app, db_session, ada, adult_default
) -> None:
    from src.api.deps import get_entitlements

    class NoAdultTier:
        def permits(self, tier: str, feature: str) -> bool:
            return feature != "uncensored"

        def require(self, tier: str, feature: str) -> None:
            return None

    await verify(app, db_session, ada)
    app.dependency_overrides[get_entitlements] = lambda: NoAdultTier()
    try:
        assert (await chat(ada)).status_code == 200 and adult_default[-1] is None
        assert (await ada.get("/api/models/defaults")).json()["adult"] is False
    finally:
        app.dependency_overrides.pop(get_entitlements, None)
