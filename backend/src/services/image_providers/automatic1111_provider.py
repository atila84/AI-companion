"""`ImageGenerationProvider` implementation backed by a local Automatic1111/
ComfyUI-compatible Stable Diffusion WebUI server.

Free and fully uncensored since it's self-hosted — same "local, no API key,
base_url-configured" shape as `services/providers/ollama_provider.py`.
"""

from typing import Any, Final

import httpx
from pydantic import BaseModel, Field

from src.services.image_providers.base import ImageGenerationConfig, ImageGenerationProvider
from src.services.providers.exceptions import ProviderAPIError


#: Added to every request and not configurable: a base model draws youthful or undressed people unprompted.
#: Always, whatever the request: nothing that reads as young.
ALWAYS_AVOID: Final[str] = (
    "child, teen, underage, young girl, young boy, childlike, childlike body, young face, baby face, schoolgirl, "
    "school uniform, loli, petite, flat chest"
)
#: Unless an explicit picture was allowed (S8.2).
CLOTHED_AVOID: Final[str] = "nude, naked, nsfw"


class LocalImageOptions(BaseModel):
    """How the local server should draw (S8.5); every field left `None` keeps the server's own current setting.

    Attributes:
        checkpoint: The model file to draw with, as the server names it (Draw Things: the file name it shows). Sent on
            every request, so pictures do not depend on whatever was last selected in the server's own window.
        width: Picture width in pixels (SDXL models want 1024).
        height: Picture height in pixels.
        steps: Sampling steps.
        lora: An add-on file the server applies (S8.6: DMD2 makes SDXL draw in 4 steps instead of 20+).
        lora_weight: How strongly the add-on applies.
        sampler: The sampler, as the server names it (DMD2 wants "LCM").
        guidance_scale: How closely to follow the prompt (DMD2 wants 1).
    """

    checkpoint: str | None = Field(default=None, min_length=1)
    width: int | None = Field(default=None, ge=256, le=2048, multiple_of=64)
    height: int | None = Field(default=None, ge=256, le=2048, multiple_of=64)
    steps: int | None = Field(default=None, ge=1, le=150)
    lora: str | None = Field(default=None, min_length=1)
    lora_weight: float = Field(default=1.0, gt=0, le=2)
    sampler: str | None = Field(default=None, min_length=1)
    guidance_scale: float | None = Field(default=None, gt=0, le=30)

    def request_fields(self) -> dict[str, Any]:
        """Return the txt2img fields for the options that are set.

        The model goes in Draw Things' `model` field only. Found live: Draw Things refuses any field it does not know
        (422 "Unrecognized keys"), so Automatic1111's `override_settings` cannot be sent alongside. A real Automatic1111
        WebUI ignores `model`: pick the checkpoint in its own window.
        """
        settings = (("width", self.width), ("height", self.height), ("steps", self.steps), ("sampler", self.sampler),
                    ("guidance_scale", self.guidance_scale), ("model", self.checkpoint))
        fields: dict[str, Any] = {key: value for key, value in settings if value is not None}
        if self.lora:
            fields["loras"] = [{"file": self.lora, "weight": self.lora_weight}]
        return fields


class Automatic1111Provider(ImageGenerationProvider):
    """Calls a local Automatic1111 `/sdapi/v1/txt2img` endpoint."""

    def __init__(
        self,
        base_url: str,
        negative_prompt: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
        options: LocalImageOptions | None = None,
    ) -> None:
        """Initialize the provider.

        Args:
            base_url: Base URL of the local Automatic1111 WebUI server, e.g.
                `"http://localhost:7860"`.
            negative_prompt: What the picture should avoid (e.g. captions and watermarks, which a base model adds
                when a prompt reads like a meme or a screenshot). Empty sends none.
            transport: Injectable for tests.
            options: Model, size and steps; `None` leaves all of them to the server.
        """
        self._options = options or LocalImageOptions()
        self._base_url = base_url.rstrip("/")
        self._negative_prompt = negative_prompt
        self._transport = transport

    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        """Generate an image via Automatic1111's txt2img endpoint.

        Args:
            prompt: The image description to generate from.
            config: `model` is informational only here; the checkpoint comes from `LocalImageOptions`, else the
                server uses whichever it currently has loaded.

        Returns:
            A `data:image/png;base64,...` URI of the generated image.

        Raises:
            ProviderAPIError: The txt2img call failed or returned no image.
        """
        try:
            clothed = "" if config.explicit_allowed else CLOTHED_AVOID
            avoid = ", ".join(part for part in (clothed, ALWAYS_AVOID, self._negative_prompt) if part)
            body = {**self._options.request_fields(), "prompt": prompt, "negative_prompt": avoid}
            async with httpx.AsyncClient(timeout=300.0, transport=self._transport) as client:
                response = await client.post(f"{self._base_url}/sdapi/v1/txt2img", json=body)
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as exc:
            raise ProviderAPIError(f"Automatic1111 request failed: {exc}") from exc

        images = payload.get("images") or []
        if not images:
            raise ProviderAPIError("Automatic1111 response contained no images.")
        return f"data:image/png;base64,{images[0]}"
