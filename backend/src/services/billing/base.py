"""The provider interface every payment processor implements, and its errors.

This is the only code that knows which processor takes the money (open decision: a high-risk
merchant account is still pending, S4.1.1), so swapping one in is a new provider class plus one
registry entry, like the model and age-verification seams.
"""

from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

from src.config import Plan
from src.models.billing import BillingEvent, CheckoutStart


class BillingUnavailableError(Exception):
    """Raised when no payment provider is configured: nobody can subscribe."""


class WebhookVerificationError(Exception):
    """Raised when a webhook is not authentic (bad or missing signature, stale timestamp, malformed body)."""


class BillingProvider(Protocol):
    """Starts subscriptions and tells us, via signed webhooks, what happened to them."""

    name: str
    #: Whether this provider can take payment at all. `False` means billing is not set up.
    available: bool

    async def create_checkout(self, user_id: UUID, plan_id: str, plan: Plan) -> CheckoutStart:
        """Begin a subscription for `user_id`.

        Returns:
            The provider's reference and, unless payment is already taken, a hosted page to send the user to.

        Raises:
            BillingUnavailableError: The provider cannot take payment right now.
        """
        ...

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> BillingEvent:
        """Verify and decode a notification. Never trust a webhook that has not passed this.

        Raises:
            WebhookVerificationError: Not authentic.
        """
        ...

    async def cancel(self, provider_ref: str) -> None:
        """Stop future renewals at the processor (the paid period still runs out).

        Raises:
            BillingUnavailableError: The processor could not be reached; the caller keeps the cancellation and retries.
        """
        ...

    async def resume(self, provider_ref: str) -> None:
        """Undo a cancellation made earlier in the same paid period.

        Raises:
            BillingUnavailableError: The processor could not be reached.
        """
        ...
