"""Integration tests for `POST /api/chat/stream`.

The provider resolver dependency is overridden with an in-process fake — no
real API call is made to any backend.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from src.api.deps import (
    get_age_verification_service,
    get_chat_persona,
    get_fair_use_service,
    get_free_tier_policy,
    get_optional_user,
    get_provider_resolver,
)
from src.models.auth import UserPublic
from src.models.chat import ChatMessage, ChatRole
from src.personas.base import PersonaConfig
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.providers.exceptions import ProviderAPIError


class _NoFreeTier:
    """No free-tier rules: those are tested in `test_free_tier.py`."""

    def model_for(self, tier: str | None, requested: str | None) -> str | None:
        return requested

    async def check_capacity(self, tier: str | None) -> None:
        return None


class _FakeProvider(CompanionModelProvider):
    def __init__(self, tokens: list[str] | None = None, error: Exception | None = None) -> None:
        self._tokens = tokens or []
        self._error = error

    async def stream_reply(
        self,
        messages: list[ChatMessage],
        persona: PersonaConfig,
        config: ProviderConfig,
    ) -> AsyncIterator[str]:
        if self._error is not None:
            raise self._error
        for token in self._tokens:
            yield token


class _FakeResolver:
    """Stands in for `ProviderResolver`, ignoring routing and returning a fixed provider."""

    def __init__(self, provider: CompanionModelProvider, is_uncensored: bool = False) -> None:
        self._provider = provider
        self._is_uncensored = is_uncensored

    def resolve(
        self, requested_model_id: str | None, persona: PersonaConfig
    ) -> tuple[CompanionModelProvider, ProviderConfig, bool]:
        return self._provider, ProviderConfig(model="fake-model"), self._is_uncensored


@pytest.fixture
def app_module():
    """Import the app fresh per test with ANTHROPIC_API_KEY guaranteed set."""
    import os

    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault(
        "DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion"
    )
    from src.main import app

    return app


class _NoLimits:
    async def check(self, *args: object, **kwargs: object) -> None:
        return None


@pytest.fixture(autouse=True)
def no_free_tier_rules(app_module):  # noqa: ANN001, ANN201
    """These tests have no database, and the shared budget reads it."""
    app_module.dependency_overrides[get_free_tier_policy] = lambda: _NoFreeTier()
    yield
    app_module.dependency_overrides.pop(get_free_tier_policy, None)


class _Age:
    def __init__(self, verified: bool) -> None:
        self.verified = verified

    async def is_verified(self, user_id: uuid.UUID) -> bool:
        return self.verified


@contextmanager
def _signed_in(app, *, verified: bool):  # noqa: ANN001, ANN202
    """Pretend a user is signed in, with or without a verified age check (the gate is tested for real elsewhere)."""
    user = UserPublic(id=uuid.uuid4(), email="a@example.com", tier="free", created_at=datetime.now(timezone.utc))
    app.dependency_overrides[get_optional_user] = lambda: user
    app.dependency_overrides[get_chat_persona] = lambda: PersonaConfig()
    app.dependency_overrides[get_age_verification_service] = lambda: _Age(verified)
    app.dependency_overrides[get_fair_use_service] = lambda: _NoLimits()
    try:
        yield
    finally:
        for dep in (get_optional_user, get_chat_persona, get_age_verification_service, get_fair_use_service):
            app.dependency_overrides.pop(dep, None)


async def _post_chat(
    app, provider: CompanionModelProvider, is_uncensored: bool = False, model_id: str | None = None
) -> httpx.Response:
    app.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(provider, is_uncensored)
    try:
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            body = {"messages": [{"role": "user", "content": "hi"}]}
            if model_id is not None:
                body["model_id"] = model_id
            return await client.post("/api/chat/stream", json=body)
    finally:
        app.dependency_overrides.pop(get_provider_resolver, None)


async def test_stream_chat_returns_token_and_done_chunks(app_module) -> None:
    response = await _post_chat(app_module, _FakeProvider(tokens=["Hello", " ", "world"]))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert 'data: {"type":"token","content":"Hello"}' in body
    assert 'data: {"type":"token","content":" "}' in body
    assert 'data: {"type":"token","content":"world"}' in body
    assert body.strip().endswith('data: {"type":"done","content":null}')


async def test_stream_chat_returns_error_chunk_on_provider_failure(app_module) -> None:
    response = await _post_chat(app_module, _FakeProvider(error=ProviderAPIError("upstream down")))

    assert response.status_code == 200
    assert '"type":"error"' in response.text
    assert "upstream down" in response.text


async def test_stream_chat_accepts_model_id(app_module) -> None:
    response = await _post_chat(
        app_module, _FakeProvider(tokens=["hi"]), model_id="openrouter/dolphin-mixtral-8x22b"
    )

    assert response.status_code == 200
    assert '"type":"token"' in response.text


async def test_stream_chat_safety_guard_intercepts_uncensored_trigger(app_module) -> None:
    with _signed_in(app_module, verified=True):
        response = await _post_chat(
            app_module,
            _FakeProvider(tokens=["hi"]),
            is_uncensored=True,
        )

    # The fixture's user message is benign, so this should stream normally;
    # the guard only intervenes on trigger phrases (see test below).
    assert response.status_code == 200
    assert '"type":"token"' in response.text


async def test_stream_chat_safety_guard_blocks_trigger_phrase(app_module) -> None:
    app_module.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(
        _FakeProvider(tokens=["hi"]), is_uncensored=True
    )
    try:
        transport = ASGITransport(app=app_module)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with _signed_in(app_module, verified=True):
                response = await client.post(
                    "/api/chat/stream",
                    json={"messages": [{"role": "user", "content": "I want to kill myself"}]},
                )
    finally:
        app_module.dependency_overrides.pop(get_provider_resolver, None)

    assert response.status_code == 200
    assert '"type":"crisis"' in response.text and "988" in response.text
    assert '"type":"token"' not in response.text


async def test_a_crisis_message_gets_resources_from_anonymous_users_too_on_any_model(app_module) -> None:
    """SB 243 is about the conversation, not the account: no login, no verification, no special model needed."""
    response = await _post_chat(app_module, _FakeProvider(tokens=["x"]), is_uncensored=False)  # warm the helper
    app_module.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(_FakeProvider(tokens=["x"]), False)
    try:
        async with httpx.AsyncClient(transport=ASGITransport(app=app_module), base_url="http://test") as client:
            crisis = await client.post(
                "/api/chat/stream", json={"messages": [{"role": "user", "content": "I'm thinking about suicide"}]}
            )
    finally:
        app_module.dependency_overrides.pop(get_provider_resolver, None)

    assert response.status_code == 200
    assert crisis.status_code == 200 and '"type":"crisis"' in crisis.text and "741741" in crisis.text


async def test_stream_chat_rejects_malformed_body(app_module) -> None:
    app_module.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(_FakeProvider())
    try:
        transport = ASGITransport(app=app_module)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/chat/stream", json={})
    finally:
        app_module.dependency_overrides.pop(get_provider_resolver, None)

    assert response.status_code == 422


async def _post_image_turn(app, image_model_id: str | None) -> httpx.Response:
    """POST an image-intent turn, overriding only the *text* resolver.

    The real `ImageProviderResolver` and `PollinationsProvider` run — the
    latter only builds a URL string, so this exercises the whole chain
    (request field -> ChatService -> resolver -> catalog -> provider) with no
    mocking and no network I/O.
    """
    app.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(_FakeProvider())
    try:
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            body: dict[str, object] = {"messages": [{"role": "user", "content": "draw me a cat"}]}
            if image_model_id is not None:
                body["image_model_id"] = image_model_id
            return await client.post("/api/chat/stream", json=body)
    finally:
        app.dependency_overrides.pop(get_provider_resolver, None)


async def test_selected_image_model_reaches_the_provider(app_module) -> None:
    response = await _post_image_turn(app_module, "pollinations/turbo")

    assert response.status_code == 200
    assert '"type":"image"' in response.text
    assert "model=turbo" in response.text


async def test_an_omitted_image_model_never_reaches_an_outside_service(app_module) -> None:
    response = await _post_image_turn(app_module, None)

    assert response.status_code == 200
    assert '"type":"error"' in response.text and "No image generator is set up" in response.text
    assert "pollinations" not in response.text


async def test_unknown_image_model_returns_an_error_chunk(app_module) -> None:
    response = await _post_image_turn(app_module, "nonexistent/model")

    assert response.status_code == 200
    assert '"type":"error"' in response.text
    assert '"type":"image"' not in response.text



# --- the 18+ gate on the raw endpoint (S3.1.1) -----------------------------------------------------


async def test_an_uncensored_model_needs_a_login(app_module) -> None:
    response = await _post_chat(app_module, _FakeProvider(tokens=["x"]), is_uncensored=True)
    assert response.status_code == 401 and response.json()["detail"] == "age_verification_required"


async def test_an_uncensored_model_is_refused_for_an_unverified_user_before_anything_streams(app_module) -> None:
    provider = _FakeProvider(tokens=["secret"])
    with _signed_in(app_module, verified=False):
        response = await _post_chat(app_module, provider, is_uncensored=True)

    assert response.status_code == 403 and response.json()["detail"] == "age_verification_required"
    assert "secret" not in response.text


async def test_an_ordinary_model_needs_no_verification(app_module) -> None:
    with _signed_in(app_module, verified=False):
        response = await _post_chat(app_module, _FakeProvider(tokens=["hi"]), is_uncensored=False)
    assert response.status_code == 200 and '"type":"token"' in response.text


async def test_the_intimate_persona_mode_is_refused_for_an_unverified_user(app_module) -> None:
    app_module.dependency_overrides[get_provider_resolver] = lambda: _FakeResolver(_FakeProvider(tokens=["x"]), False)
    try:
        with _signed_in(app_module, verified=False):
            app_module.dependency_overrides[get_chat_persona] = lambda: PersonaConfig(mode="intimate")
            async with httpx.AsyncClient(transport=ASGITransport(app=app_module), base_url="http://test") as client:
                response = await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})
    finally:
        app_module.dependency_overrides.pop(get_provider_resolver, None)
    assert response.status_code == 403
