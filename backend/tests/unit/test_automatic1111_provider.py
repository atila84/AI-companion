"""The local Stable Diffusion provider (Automatic1111-style API, e.g. Draw Things)."""

import json

import httpx
import pytest

from src.services.image_providers.automatic1111_provider import ALWAYS_AVOID, CLOTHED_AVOID, Automatic1111Provider
from src.services.image_providers.base import ImageGenerationConfig
from src.services.providers.exceptions import ProviderAPIError

CONFIG = ImageGenerationConfig(model="sdxl")


def server(seen: list[dict], reply: dict | None = None, status: int = 200) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "body": json.loads(request.content)})
        return httpx.Response(status, json=reply if reply is not None else {"images": ["QUJD"]})

    return httpx.MockTransport(handle)


async def test_it_posts_the_prompt_with_the_negative_prompt_and_returns_a_data_uri() -> None:
    seen: list[dict] = []
    provider = Automatic1111Provider("http://localhost:7860/", "text, watermark", server(seen))

    result = await provider.generate_image("a red apple", CONFIG)

    assert result == "data:image/png;base64,QUJD"
    assert seen == [{"path": "/sdapi/v1/txt2img", "body": {"prompt": "a red apple", "negative_prompt": f"{CLOTHED_AVOID}, {ALWAYS_AVOID}, text, watermark"}}]


async def test_the_safety_part_of_the_negative_prompt_cannot_be_configured_away() -> None:
    seen: list[dict] = []

    await Automatic1111Provider("http://x", "", server(seen)).generate_image("p", CONFIG)

    assert seen[0]["body"] == {"prompt": "p", "negative_prompt": f"{CLOTHED_AVOID}, {ALWAYS_AVOID}"}


async def test_an_allowed_explicit_picture_drops_only_the_clothing_part_never_the_youth_part() -> None:
    """S8.2: nudity may be drawn once allowed; anything young is avoided whatever happens."""
    seen: list[dict] = []

    await Automatic1111Provider("http://x", "", server(seen)).generate_image("p", CONFIG.model_copy(update={"explicit_allowed": True}))

    avoid = seen[0]["body"]["negative_prompt"]
    assert avoid == ALWAYS_AVOID and "nude" not in avoid
    assert all(word in avoid for word in ("child", "teen", "underage", "childlike", "young face", "schoolgirl"))


async def test_a_failing_or_empty_server_is_a_provider_error() -> None:
    with pytest.raises(ProviderAPIError):
        await Automatic1111Provider("http://x", "", server([], status=500)).generate_image("p", CONFIG)
    with pytest.raises(ProviderAPIError, match="no images"):
        await Automatic1111Provider("http://x", "", server([], reply={"images": []})).generate_image("p", CONFIG)
