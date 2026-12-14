"""The `ImageGenerationProvider` interface.

Mirrors `services/providers/base.py::CompanionModelProvider`: no code outside
this module and its concrete implementations may know which image-generation
backend is in use. Unlike chat replies, image generation is a single-shot
result rather than a token stream, so the interface returns one value instead
of yielding an `AsyncIterator`.
"""

from abc import ABC, abstractmethod

from pydantic import BaseModel


class ImageGenerationConfig(BaseModel):
    """Provider-agnostic generation settings for a single image request.

    Attributes:
        model: Backend-specific model identifier.
    """

    model: str
    #: The catalog entry this resolved from, so usage can be priced (S4.2.1). `None` when unknown.
    catalog_id: str | None = None
    #: The backend sends the prompt to someone else's server (`ImageCatalogEntry.external`).
    external: bool = False
    #: The request is sexual and was allowed (S8.2): the backend may stop steering away from nudity. Never youth.
    explicit_allowed: bool = False


class ImageGenerationProvider(ABC):
    """Abstraction every image-generation backend implements."""

    @abstractmethod
    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        """Generate a single image for the given prompt.

        Args:
            prompt: The image description to generate from.
            config: Model parameters for this request.

        Returns:
            An image URL or a `data:image/...;base64,...` URI the frontend
            can load directly in an `<img>` tag.

        Raises:
            ProviderConfigError: The backend is misconfigured.
            ProviderAPIError: The backend call failed.
        """
        raise NotImplementedError
