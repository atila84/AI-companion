"""Concrete billing providers and the registry that picks one from settings."""

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import ValidationError

from src.config import Plan, Settings
from src.models.billing import BillingEvent, CheckoutStart
from src.services.billing import signing
from src.services.billing.base import BillingProvider, BillingUnavailableError, WebhookVerificationError


class NoProvider:
    """No processor configured: billing is off. Nobody can subscribe and every webhook is refused."""

    name: Final[str] = "none"
    available: Final[bool] = False

    async def create_checkout(self, user_id: UUID, plan_id: str, plan: Plan) -> CheckoutStart:
        """Always refuses."""
        raise BillingUnavailableError("No billing provider is configured")

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> BillingEvent:
        """Always refuses: with no provider there is nothing legitimate to receive."""
        raise WebhookVerificationError("no billing provider is configured")

    async def cancel(self, provider_ref: str) -> None:  # pragma: no cover - nothing is ever subscribed
        """Nothing to cancel."""

    async def resume(self, provider_ref: str) -> None:  # pragma: no cover - nothing is ever subscribed
        """Nothing to resume."""


class DevStubProvider:
    """**Development only.** Takes no payment: a checkout is 'paid' at once. Webhooks are real in form: signed JSON.

    It exists so the whole subscription flow, including renewals, failures and chargebacks, can be
    exercised locally and in tests without a merchant account. It must never be enabled in production.
    """

    name: Final[str] = "dev_stub"
    available: Final[bool] = True

    def __init__(self, settings: Settings) -> None:
        """Initialize the stub.

        Args:
            settings: Supplies the webhook secret.
        """
        self._secret = settings.billing_webhook_secret

    async def create_checkout(self, user_id: UUID, plan_id: str, plan: Plan) -> CheckoutStart:
        """'Take payment' immediately."""
        return CheckoutStart(ref=f"dev-sub-{user_id}-{plan_id}-{datetime.now().timestamp():.0f}", redirect_url=None, paid=True)

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> BillingEvent:
        """Verify the signature, then decode the JSON body into a `BillingEvent`."""
        signing.verify(self._secret, headers, body)
        try:
            return BillingEvent.model_validate(json.loads(body))
        except (ValueError, ValidationError):
            raise WebhookVerificationError("malformed event") from None

    async def cancel(self, provider_ref: str) -> None:
        """Nothing to do: the stub has no processor-side state."""

    async def resume(self, provider_ref: str) -> None:
        """Nothing to do: the stub has no processor-side state."""


def build_billing_provider(settings: Settings) -> BillingProvider:
    """Choose the provider named by `BILLING_PROVIDER`; `none` (the default) means billing is off."""
    if settings.billing_provider == "dev_stub":
        return DevStubProvider(settings)
    return NoProvider()
