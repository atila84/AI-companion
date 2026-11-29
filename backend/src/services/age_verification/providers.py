"""Concrete providers and the registry that picks one from settings.

Real vendors (open decision #2 in `product/product.md`) arrive as one new class
here plus one registry entry, exactly like the LLM provider seam.
"""

import logging
from typing import Final
from uuid import UUID

from src.config import Settings
from src.models.age_verification import VerificationStart, VerificationStatus
from src.services.age_verification.base import AgeVerificationProvider, AgeVerificationUnavailableError

logger = logging.getLogger(__name__)


class NoProvider:
    """No vendor configured: fail closed. Nobody can verify, so nobody reaches the 18+ tier."""

    name: Final[str] = "none"
    available: Final[bool] = False

    async def start(self, user_id: UUID) -> VerificationStart:
        """Always refuses."""
        raise AgeVerificationUnavailableError("No age-verification provider is configured")

    async def check(self, ref: str) -> VerificationStatus:  # pragma: no cover - nothing is ever started
        """Never reached: no check can have been started."""
        return VerificationStatus.FAILED


class DevStubProvider:
    """**Development only.** Marks everyone verified at once, with no real check.

    It exists so the 18+ tier can be exercised locally. It is *not* age verification and
    must never be enabled in production: it is opt-in by name and logs a warning at startup.
    """

    name: Final[str] = "dev_stub"
    available: Final[bool] = True

    async def start(self, user_id: UUID) -> VerificationStart:
        """Approve immediately."""
        return VerificationStart(ref=f"dev-{user_id}", redirect_url=None, status=VerificationStatus.VERIFIED)

    async def check(self, ref: str) -> VerificationStatus:
        """Everything it started is verified."""
        return VerificationStatus.VERIFIED


def build_age_provider(settings: Settings) -> AgeVerificationProvider:
    """Choose the provider named by `AGE_VERIFICATION_PROVIDER`.

    Args:
        settings: Application settings.

    Returns:
        The provider. Defaults to `NoProvider`, which keeps the 18+ tier closed.
    """
    if settings.age_verification_provider == "dev_stub":
        logger.warning("AGE_VERIFICATION_PROVIDER=dev_stub: everyone is 'verified'. Development only, never production.")
        return DevStubProvider()
    return NoProvider()
