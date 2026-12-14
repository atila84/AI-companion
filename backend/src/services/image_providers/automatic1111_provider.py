"""`ImageGenerationProvider` implementation backed by a local Automatic1111/
ComfyUI-compatible Stable Diffusion WebUI server.

Free and fully uncensored since it's self-hosted — same "local, no API key,
base_url-configured" shape as `services/providers/ollama_provider.py`.
"""

from typing import Final

import httpx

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


class Automatic1111Provider(ImageGenerationProvider):
    """Calls a local Automatic1111 `/sdapi/v1/txt2img` endpoint."""

    def __init__(
        self, base_url: str, negative_prompt: str = "", transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        """Initialize the provider.

        Args:
            base_url: Base URL of the local Automatic1111 WebUI server, e.g.
                `"http://localhost:7860"`.
            negative_prompt: What the picture should avoid (e.g. captions and watermarks, which a base model adds
                when a prompt reads like a meme or a screenshot). Empty sends none.
            transport: Injectable for tests.
        """
        self._base_url = base_url.rstrip("/")
        self._negative_prompt = negative_prompt
        self._transport = transport

    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        """Generate an image via Automatic1111's txt2img endpoint.

        Args:
            prompt: The image description to generate from.
            config: `model` is informational only here — the WebUI generates
                with whichever checkpoint it currently has loaded.

        Returns:
            A `data:image/png;base64,...` URI of the generated image.

        Raises:
            ProviderAPIError: The txt2img call failed or returned no image.
        """
        try:
            clothed = "" if config.explicit_allowed else CLOTHED_AVOID
            avoid = ", ".join(part for part in (clothed, ALWAYS_AVOID, self._negative_prompt) if part)
            body = {"prompt": prompt, "negative_prompt": avoid}
            async with httpx.AsyncClient(timeout=120.0, transport=self._transport) as client:
                response = await client.post(f"{self._base_url}/sdapi/v1/txt2img", json=body)
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as exc:
            raise ProviderAPIError(f"Automatic1111 request failed: {exc}") from exc

        images = payload.get("images") or []
        if not images:
            raise ProviderAPIError("Automatic1111 response contained no images.")
        return f"data:image/png;base64,{images[0]}"
