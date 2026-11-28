"""Unit tests for `PollinationsProvider`."""

from urllib.parse import parse_qs, urlparse

from src.services.image_providers.base import ImageGenerationConfig
from src.services.image_providers.pollinations_provider import PollinationsProvider


async def test_url_carries_the_prompt_and_model() -> None:
    url = await PollinationsProvider().generate_image("a red fox", ImageGenerationConfig(model="turbo"))

    parsed = urlparse(url)
    assert parsed.path.endswith("/a%20red%20fox")
    assert parse_qs(parsed.query)["model"] == ["turbo"]


async def test_same_prompt_gets_a_different_seed_each_time() -> None:
    """Pollinations caches by URL; without a fresh seed "another one" is the same picture."""
    provider, config = PollinationsProvider(), ImageGenerationConfig(model="flux")

    urls = {await provider.generate_image("a red fox", config) for _ in range(5)}

    assert len(urls) > 1
