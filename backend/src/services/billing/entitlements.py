"""What each tier unlocks (`VISION.md` §8), and the refusal when a feature needs a higher one."""

from typing import Final

from src.config import DEFAULT_TIER_FEATURES, Settings

#: The tier used for anyone whose tier is not recognised: the least generous, never the most.
FALLBACK_TIER: Final[str] = "free"
#: Cheapest-first, to name which tier a locked feature needs.
TIER_ORDER: Final[tuple[str, ...]] = ("free", "companion", "intimate")

Feature = str  # "media" | "video" | "uncensored" | "persona_authoring"


class UpgradeRequiredError(Exception):
    """Raised when a feature needs a paid tier the user does not have."""

    def __init__(self, feature: str, needed_tier: str) -> None:
        """Describe what was refused and which tier would allow it."""
        super().__init__(f"{feature} needs the {needed_tier} tier")
        self.feature = feature
        self.needed_tier = needed_tier


class Entitlements:
    """Answers "may a user on this tier use this feature?"."""

    def __init__(self, settings: Settings) -> None:
        """Initialize from settings.

        Args:
            settings: `billing_provider` decides whether gating is on at all.
        """
        #: Gating is on only once billing is set up. With no provider nobody *can* upgrade, so gating would
        #: lock everyone out of paid features; that is the right behaviour for an unlaunched app and local dev.
        self.enforced = settings.billing_provider != "none"

    @staticmethod
    def allows(tier: str, feature: Feature) -> bool:
        """Whether `tier` includes `feature`, ignoring whether gating is on."""
        return feature in DEFAULT_TIER_FEATURES.get(tier, DEFAULT_TIER_FEATURES[FALLBACK_TIER])

    def permits(self, tier: str, feature: Feature) -> bool:
        """Whether a user on `tier` may use `feature` now (always, while gating is off)."""
        return not self.enforced or self.allows(tier, feature)

    def require(self, tier: str, feature: Feature) -> None:
        """Raise `UpgradeRequiredError` unless the user's tier includes `feature` (or gating is off).

        Raises:
            UpgradeRequiredError: The feature needs a higher tier.
        """
        if self.permits(tier, feature):
            return
        needed = next(t for t in TIER_ORDER if self.allows(t, feature))
        raise UpgradeRequiredError(feature, needed)

    def features_of(self, tier: str) -> list[str]:
        """The features a tier includes, sorted, for the plan cards."""
        return sorted(DEFAULT_TIER_FEATURES.get(tier, frozenset()))
