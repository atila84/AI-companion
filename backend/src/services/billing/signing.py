"""Webhook signatures: HMAC-SHA256 over `timestamp.body`, with a freshness window.

The processor and we share a secret. A webhook that does not carry a valid signature must change
nothing, otherwise anyone who can reach the endpoint could grant themselves a paid tier.
"""

import hashlib
import hmac
import time
from collections.abc import Mapping

from pydantic import SecretStr

from src.services.billing.base import WebhookVerificationError

SIGNATURE_HEADER = "x-billing-signature"
TIMESTAMP_HEADER = "x-billing-timestamp"
#: How old a signed webhook may be. Bounds replay of a captured request.
TOLERANCE_SECONDS = 300


def sign(secret: SecretStr, body: bytes, timestamp: int) -> str:
    """Return `sha256=<hex>` for `timestamp.body` (used by the stub and by tests to make valid webhooks)."""
    mac = hmac.new(secret.get_secret_value().encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify(secret: SecretStr | None, headers: Mapping[str, str], body: bytes, now: float | None = None) -> None:
    """Raise unless the request is signed with `secret` and fresh.

    Args:
        secret: The shared secret. `None` means none is configured, so nothing can be authentic.
        headers: Request headers (names compared case-insensitively).
        body: The raw request body, exactly as received.
        now: Current time; injectable for tests.

    Raises:
        WebhookVerificationError: Missing or wrong signature, stale or malformed timestamp, or no secret.
    """
    if secret is None or not secret.get_secret_value():
        raise WebhookVerificationError("no webhook secret configured")
    lowered = {k.lower(): v for k, v in headers.items()}
    signature, stamp = lowered.get(SIGNATURE_HEADER), lowered.get(TIMESTAMP_HEADER)
    if not signature or not stamp:
        raise WebhookVerificationError("missing signature or timestamp")
    try:
        timestamp = int(stamp)
    except ValueError:
        raise WebhookVerificationError("malformed timestamp") from None
    if abs((time.time() if now is None else now) - timestamp) > TOLERANCE_SECONDS:
        raise WebhookVerificationError("stale timestamp")
    if not hmac.compare_digest(signature, sign(secret, body, timestamp)):
        raise WebhookVerificationError("bad signature")
