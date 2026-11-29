"""What generation costs, as one reviewable table.

**Every number here is an estimate to validate** against current vendor price lists before it is
used for anything financial (`VISION.md` §5). They are kept deliberately on the high side so margin is
not overstated. Free and local models cost nothing in cash (GPU and electricity for local ones are not
modelled). A model *not* in the table but marked `paid` in the catalog is recorded with `priced=False`, so
a missing price is visible in the report as "this cost is a floor" instead of a silent zero.
"""

from dataclasses import dataclass
from typing import Final

from src.config import Settings
from src.models.usage import MICROS_PER_USD


@dataclass(frozen=True)
class TokenPrice:
    """USD per million tokens."""

    input_usd_per_mtok: float
    output_usd_per_mtok: float


#: Text models, by catalog id. [VALIDATE] all.
TEXT_PRICES: Final[dict[str, TokenPrice]] = {
    "claude/claude-opus-5": TokenPrice(15.0, 75.0),
    "openrouter/llama-3.1-8b-instruct": TokenPrice(0.10, 0.10),
    "openrouter/gpt-4.1": TokenPrice(2.0, 8.0),
    "openrouter/gemini-2.5-pro": TokenPrice(1.25, 10.0),
    "openrouter/grok-4": TokenPrice(3.0, 15.0),
    "openrouter/dolphin-mixtral-8x22b": TokenPrice(1.2, 1.2),
    "openrouter/lumimaid-70b": TokenPrice(3.5, 3.5),
}

#: USD per generated image, by catalog id. [VALIDATE]
IMAGE_PRICES: Final[dict[str, float]] = {"openai/dall-e-3": 0.04}

#: USD per generated video clip, by catalog id. [VALIDATE] Video is the expensive one.
VIDEO_PRICES: Final[dict[str, float]] = {"openai/sora-2": 1.00}


@dataclass(frozen=True)
class Priced:
    """A cost, and whether it rests on a known price."""

    cost_micros: int
    priced: bool


class UsagePricing:
    """Turns a generation into a cost, using the catalog to know what is free."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the pricing.

        Args:
            settings: Supplies the catalogs, so "free" is read from there rather than guessed.
        """
        self._free_text = {e.id for e in settings.model_catalog if e.cost_tier == "free"}
        self._free_image = {e.id for e in settings.image_model_catalog if e.cost_tier == "free"}
        self._free_video = {e.id for e in settings.video_model_catalog if e.cost_tier == "free"}

    def text(self, catalog_id: str | None, input_tokens: int, output_tokens: int) -> Priced:
        """Cost of a text generation."""
        price = TEXT_PRICES.get(catalog_id or "")
        if price is not None:
            usd = (input_tokens * price.input_usd_per_mtok + output_tokens * price.output_usd_per_mtok) / 1_000_000
            return Priced(round(usd * MICROS_PER_USD), True)
        return Priced(0, catalog_id in self._free_text)

    def image(self, catalog_id: str | None, units: int) -> Priced:
        """Cost of `units` generated images."""
        if catalog_id in IMAGE_PRICES:
            return Priced(round(IMAGE_PRICES[catalog_id] * units * MICROS_PER_USD), True)  # type: ignore[index]
        return Priced(0, catalog_id in self._free_image)

    def video(self, catalog_id: str | None, units: int) -> Priced:
        """Cost of `units` generated video clips."""
        if catalog_id in VIDEO_PRICES:
            return Priced(round(VIDEO_PRICES[catalog_id] * units * MICROS_PER_USD), True)  # type: ignore[index]
        return Priced(0, catalog_id in self._free_video)
