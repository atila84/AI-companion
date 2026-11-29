"""The provider interface every age-verification vendor implements, and its errors."""

from typing import Protocol
from uuid import UUID

from src.models.age_verification import VerificationStart, VerificationStatus


class AgeVerificationUnavailableError(Exception):
    """Raised when no provider is configured. The 18+ tier then stays closed to everyone."""


class AgeVerificationRequiredError(Exception):
    """Raised when something needs the 18+ tier and the user has no verified age check."""


class AgeVerificationProvider(Protocol):
    """Starts and checks age verifications. The only code that knows which vendor is in use.

    Implementations must never return, and the service never stores, any identity data:
    only an opaque reference and a pass/fail/pending outcome.
    """

    name: str
    #: Whether this provider can actually verify anyone. `False` keeps the 18+ tier closed.
    available: bool

    async def start(self, user_id: UUID) -> VerificationStart:
        """Begin a check for `user_id`.

        Returns:
            A reference, and a URL to send the user to unless the outcome is already known.

        Raises:
            AgeVerificationUnavailableError: The vendor cannot run checks right now.
        """
        ...

    async def check(self, ref: str) -> VerificationStatus:
        """Return the current outcome of a check started earlier."""
        ...
