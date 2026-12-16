"""The `ImageGenerationProvider` interface.

Mirrors `services/providers/base.py::CompanionModelProvider`: no code outside
this module and its concrete implementations may know which image-generation
backend is in use. Unlike chat replies, image generation is a single-shot
result rather than a token stream, so the interface returns one value instead
of yielding an `AsyncIterator`.
"""

import re
from abc import ABC, abstractmethod
from typing import Final

from pydantic import BaseModel, Field

#: Sent with every local picture and not configurable: a base model draws youthful or undressed people unprompted.
#: Always, whatever the request and whichever local backend: nothing that reads as young.
ALWAYS_AVOID: Final[str] = (
    "child, teen, underage, young girl, young boy, childlike, childlike body, young face, baby face, schoolgirl, "
    "school uniform, loli, petite, flat chest"
)
#: Unless an explicit picture was allowed (S8.2).
CLOTHED_AVOID: Final[str] = "nude, naked, nsfw"
#: S8.12: when nudity was asked for. Without it "naked on the bed, legs spread" came back in lingerie.
NUDE_AVOID: Final[str] = "clothes, clothed, dress, shirt, lingerie, bra, panties, underwear, stockings"
#: A face key names a stored crop (`assets/faces/<key>.jpg`); never a path or an address.
FACE_KEY: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_-]{1,40}$")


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
    #: S8.7: the companion's face to keep (her portrait key), set only for pictures of her. A backend that cannot use a
    #: face reference ignores it.
    face_key: str | None = Field(default=None, pattern=FACE_KEY.pattern)
    #: S8.12: nudity was asked for (and allowed), so the backend steers away from clothes (`NUDE_AVOID`).
    nude: bool = False
    #: S8.12: someone else is in the picture by request (a partner act), so "multiple people" is not avoided.
    with_partner: bool = False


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
