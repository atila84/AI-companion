"""Factory for turning an `ImageProviderId` into an `ImageGenerationProvider`.

Mirrors `services/providers/registry.py::build_provider`: a deliberately dumb
dict lookup, not a plugin-discovery mechanism. Adding a new image backend
means one new `ImageGenerationProvider` subclass plus one entry here.
"""

from collections.abc import Callable
from enum import Enum
from functools import lru_cache
from typing import TYPE_CHECKING

import openai

from src.services.image_providers.automatic1111_provider import Automatic1111Provider, LocalImageOptions
from src.services.comfyui_client import ComfyUIClient
from src.services.image_providers.base import ImageGenerationProvider
from src.services.image_providers.comfyui_image_provider import ComfyUIImageProvider
from src.services.image_providers.openai_image_provider import OpenAIImageProvider
from src.services.image_providers.pollinations_provider import PollinationsProvider
from src.services.providers.exceptions import ProviderConfigError

if TYPE_CHECKING:
    from src.config import Settings


class ImageProviderId(str, Enum):
    """Identifies which `ImageGenerationProvider` implementation to use."""

    POLLINATIONS = "pollinations"
    AUTOMATIC1111 = "automatic1111"
    OPENAI = "openai"
    COMFYUI = "comfyui"


@lru_cache
def _openai_client(api_key: str) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(api_key=api_key)


def _build_pollinations(settings: "Settings") -> ImageGenerationProvider:
    return PollinationsProvider()


def _build_automatic1111(settings: "Settings") -> ImageGenerationProvider:
    if not settings.automatic1111_base_url:
        raise ProviderConfigError("AUTOMATIC1111_BASE_URL is not set.")
    options = LocalImageOptions(
        checkpoint=settings.local_image_checkpoint,
        width=settings.local_image_width,
        height=settings.local_image_height,
        steps=settings.local_image_steps,
        lora=settings.local_image_lora,
        lora_weight=settings.local_image_lora_weight,
        sampler=settings.local_image_sampler,
        guidance_scale=settings.local_image_guidance_scale,
    )
    return Automatic1111Provider(settings.automatic1111_base_url, settings.local_image_negative_prompt, options=options)


def _build_comfyui_image(settings: "Settings") -> ImageGenerationProvider:
    if not settings.comfyui_base_url:
        raise ProviderConfigError("COMFYUI_BASE_URL is not set.")
    client = ComfyUIClient(
        settings.comfyui_base_url,
        settings.comfyui_image_timeout_seconds,
        slow_hint="Raise COMFYUI_IMAGE_TIMEOUT_SECONDS, or use fewer steps or a speed add-on in the workflow.",
    )
    return ComfyUIImageProvider(
        client, settings.comfyui_workflow_dir, settings.companion_faces_dir, settings.local_image_negative_prompt
    )


def _build_openai_image(settings: "Settings") -> ImageGenerationProvider:
    if not settings.openai_api_key:
        raise ProviderConfigError("OPENAI_API_KEY is not set.")
    return OpenAIImageProvider(_openai_client(settings.openai_api_key))


_IMAGE_PROVIDER_FACTORIES: dict[ImageProviderId, "Callable[[Settings], ImageGenerationProvider]"] = {
    ImageProviderId.POLLINATIONS: _build_pollinations,
    ImageProviderId.AUTOMATIC1111: _build_automatic1111,
    ImageProviderId.OPENAI: _build_openai_image,
    ImageProviderId.COMFYUI: _build_comfyui_image,
}


def build_image_provider(provider_id: ImageProviderId, settings: "Settings") -> ImageGenerationProvider:
    """Build an `ImageGenerationProvider` for `provider_id`.

    Args:
        provider_id: Which provider implementation to build.
        settings: Application settings, supplying credentials/endpoints.

    Returns:
        A ready-to-use `ImageGenerationProvider`.

    Raises:
        ProviderConfigError: `provider_id` is unknown, or its required
            credentials are not configured.
    """
    factory = _IMAGE_PROVIDER_FACTORIES.get(provider_id)
    if factory is None:
        raise ProviderConfigError(f"Unknown image provider: {provider_id!r}")
    return factory(settings)
