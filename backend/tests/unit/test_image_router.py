"""Unit tests for `ImageProviderResolver`'s routing."""

import pytest

from src.config import Settings
from src.services.image_providers.pollinations_provider import PollinationsProvider
from src.services.image_router import ImageProviderResolver
from src.services.providers.exceptions import ProviderConfigError


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    monkeypatch.delenv("AUTOMATIC1111_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def resolver(settings: Settings) -> ImageProviderResolver:
    return ImageProviderResolver(settings)


def test_the_default_never_sends_a_request_to_an_outside_service(resolver: ImageProviderResolver) -> None:
    """With no local generator configured the request fails; it must not quietly go to Pollinations."""
    with pytest.raises(ProviderConfigError, match="No image generator is set up"):
        resolver.resolve()


def test_every_backend_that_leaves_this_machine_is_marked_external() -> None:
    settings = Settings(_env_file=None, anthropic_api_key="x")  # type: ignore[call-arg]
    assert {e.id for e in settings.image_model_catalog if not e.external} == {"automatic1111/sdxl", "comfyui/sdxl-face"}
    assert settings.default_image_model_id == "automatic1111/sdxl"


def test_explicit_model_id_is_honored(resolver: ImageProviderResolver) -> None:
    provider, _ = resolver.resolve("pollinations/flux")

    assert isinstance(provider, PollinationsProvider)


def test_resolve_raises_for_unknown_model_id(resolver: ImageProviderResolver) -> None:
    with pytest.raises(ProviderConfigError):
        resolver.resolve("nonexistent/model")


def test_resolve_raises_for_disabled_provider(resolver: ImageProviderResolver) -> None:
    with pytest.raises(ProviderConfigError):
        resolver.resolve("automatic1111/sdxl")
