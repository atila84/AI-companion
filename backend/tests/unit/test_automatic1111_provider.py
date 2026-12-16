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


async def test_the_configured_model_size_and_steps_are_sent_with_every_picture() -> None:
    """S8.5: the picture must not depend on whatever Draw Things last had selected."""
    from src.services.image_providers.automatic1111_provider import LocalImageOptions

    seen: list[dict] = []
    options = LocalImageOptions(checkpoint="lustify_sdxl.safetensors", width=1024, height=1024, steps=30)
    await Automatic1111Provider("http://x", "", server(seen), options=options).generate_image("p", CONFIG)

    body = seen[0]["body"]
    assert body["model"] == "lustify_sdxl.safetensors"
    assert (body["width"], body["height"], body["steps"]) == (1024, 1024, 30)
    assert ALWAYS_AVOID in body["negative_prompt"] and body["prompt"] == "p"


async def test_nothing_configured_leaves_the_server_its_own_model_and_size() -> None:
    seen: list[dict] = []
    await Automatic1111Provider("http://x", "", server(seen)).generate_image("p", CONFIG)

    assert not {"model", "width", "height", "steps", "loras", "sampler", "guidance_scale"} & set(seen[0]["body"])


#: The txt2img fields Draw Things accepts that this provider uses; it answers 422 to any other (found live, S8.5).
_DRAW_THINGS_FIELDS = {"prompt", "negative_prompt", "model", "width", "height", "steps", "sampler", "guidance_scale", "loras"}


async def test_every_field_sent_is_one_draw_things_accepts() -> None:
    from src.services.image_providers.automatic1111_provider import LocalImageOptions

    seen: list[dict] = []
    options = LocalImageOptions(checkpoint="m.ckpt", width=1024, height=1024, steps=4, lora="dmd2.ckpt", sampler="LCM",
                                guidance_scale=1.5)
    await Automatic1111Provider("http://x", "neg", server(seen), options=options).generate_image(
        "p", CONFIG.model_copy(update={"explicit_allowed": True})
    )

    assert set(seen[0]["body"]) <= _DRAW_THINGS_FIELDS


async def test_the_speed_add_on_is_sent_with_its_sampler_and_guidance() -> None:
    """S8.6, measured live: SDXL + DMD2 at 4 steps, LCM, guidance 1 drew in 17-26 s instead of ~130 s."""
    from src.services.image_providers.automatic1111_provider import LocalImageOptions

    seen: list[dict] = []
    options = LocalImageOptions(steps=4, lora="dmd2.ckpt", lora_weight=0.8, sampler="LCM", guidance_scale=1.5)
    await Automatic1111Provider("http://x", "", server(seen), options=options).generate_image("p", CONFIG)

    body = seen[0]["body"]
    assert body["loras"] == [{"file": "dmd2.ckpt", "weight": 0.8}]
    assert (body["sampler"], body["guidance_scale"], body["steps"]) == ("LCM", 1.5, 4)


@pytest.mark.parametrize("guidance", [1.0, 0.5])
def test_a_guidance_that_would_ignore_the_avoid_list_is_refused(guidance: float) -> None:
    """At guidance 1 the server skips the negative prompt, so the youth terms would be sent and ignored."""
    from pydantic import ValidationError

    from src.services.image_providers.automatic1111_provider import LocalImageOptions

    with pytest.raises(ValidationError):
        LocalImageOptions(guidance_scale=guidance)


async def test_naked_asked_for_steers_away_from_clothes_and_keeps_the_youth_part() -> None:
    """S8.12: "naked on the bed, legs spread" came back in lingerie."""
    from src.services.image_providers.base import NUDE_AVOID

    seen: list[dict] = []
    config = CONFIG.model_copy(update={"explicit_allowed": True, "nude": True})

    await Automatic1111Provider("http://x", "", server(seen)).generate_image("p", config)

    assert seen[0]["body"]["negative_prompt"] == f"{NUDE_AVOID}, {ALWAYS_AVOID}"
