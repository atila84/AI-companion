"""Production-safe defaults (S6.4.1): unsafe production config fails fast; headers and size limit are in place."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from src.api.hardening import MAX_BODY_BYTES, BodyLimitMiddleware, SecurityHeadersMiddleware
from src.config import Settings
from tests.conftest import TEST_ENCRYPTION_KEY

SAFE = dict(
    anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x", message_encryption_keys=TEST_ENCRYPTION_KEY,
    free_model_id="openrouter/llama-3.1-8b-instruct", app_env="production", auth_cookie_secure=True, email_backend="smtp",
    cors_allow_origins=["https://app.example.com"], frontend_base_url="https://app.example.com",
)


def build(**over: object) -> Settings:
    return Settings(_env_file=None, **(SAFE | over))  # type: ignore[arg-type]


def test_a_safe_production_config_starts() -> None:
    assert build().app_env == "production"


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"auth_cookie_secure": False}, "AUTH_COOKIE_SECURE"),
        ({"age_verification_provider": "dev_stub"}, "AGE_VERIFICATION_PROVIDER"),
        ({"billing_provider": "dev_stub", "billing_webhook_secret": SecretStr("s")}, "BILLING_PROVIDER"),
        ({"billing_provider": "dev_stub"}, "BILLING_WEBHOOK_SECRET"),
        ({"email_backend": "console"}, "EMAIL_BACKEND"),
        ({"free_model_id": None}, "FREE_MODEL_ID"),
        ({"free_model_id": "nope/nope"}, "not in the model catalog"),
        ({"free_model_id": "ollama/dolphin-llama3"}, "uncensored"),
        ({"free_daily_budget_usd": None}, "FREE_DAILY_BUDGET_USD"),
        ({"fair_use_enabled": False}, "FAIR_USE_ENABLED"),
        ({"allow_unchecked_explicit_images": True}, "ALLOW_UNCHECKED_EXPLICIT_IMAGES"),
        ({"cors_allow_origins": ["http://localhost:5173"]}, "https://"),
        ({"frontend_base_url": "http://app.example.com"}, "https://"),
    ],
)
def test_each_unsafe_production_setting_refuses_to_start_and_says_why(over: dict, needle: str) -> None:
    with pytest.raises(ValidationError) as caught:
        build(**over)

    assert needle in str(caught.value)


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(ValidationError) as caught:
        build(auth_cookie_secure=False, email_backend="console")
    assert "AUTH_COOKIE_SECURE" in str(caught.value) and "EMAIL_BACKEND" in str(caught.value)


def test_development_keeps_its_shortcuts() -> None:
    Settings(_env_file=None, **{**SAFE, "app_env": "development", "auth_cookie_secure": False, "email_backend": "console",  # type: ignore[arg-type]
                                "age_verification_provider": "dev_stub", "cors_allow_origins": ["http://localhost:5173"]})


def make_app(hsts: bool) -> TestClient:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware, hsts=hsts)
    app.add_middleware(BodyLimitMiddleware)

    @app.get("/api/x")
    def api() -> dict[str, int]:
        return {"x": 1}

    @app.get("/other")
    def other() -> dict[str, int]:
        return {"x": 1}

    @app.post("/api/echo")
    def echo(body: dict) -> dict:  # noqa: ANN001
        return body

    return TestClient(app)


def test_every_response_carries_the_hardening_headers() -> None:
    headers = make_app(hsts=False).get("/other").headers

    assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer" and "default-src 'none'" in headers["content-security-policy"]
    assert "strict-transport-security" not in headers and "cache-control" not in headers


def test_api_responses_are_never_cached_and_production_adds_hsts() -> None:
    headers = make_app(hsts=True).get("/api/x").headers

    assert headers["cache-control"] == "no-store" and "max-age=" in headers["strict-transport-security"]


def test_an_oversized_request_is_refused_before_it_is_read() -> None:
    client = make_app(hsts=False)

    big = client.post("/api/echo", content=b"x" * (MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})
    small = client.post("/api/echo", json={"a": 1})

    assert big.status_code == 413 and big.json() == {"detail": "request_too_large"}
    assert small.status_code == 200


def test_the_suite_can_never_reach_a_developers_real_email_or_local_image_servers() -> None:
    """`.env` holds a developer's real SMTP login and local servers; tests must not inherit them (`tests/conftest.py`)."""
    import os

    from src.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()

    assert settings.email_backend == "console"
    assert not settings.automatic1111_base_url and not settings.comfyui_base_url
    assert os.environ["EMAIL_BACKEND"] == "console"
