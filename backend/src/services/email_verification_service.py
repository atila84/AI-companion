"""Proving that a person owns the email address they signed up with (S6.6.1).

A link is a bearer secret, handled exactly like a password-reset link: random, stored only as a hash, single-use
(consumed atomically), expiring and replaced by a newer one. Sending is throttled per account and happens in the
background so a slow mail server never slows sign-up. Google sign-in counts as verified (Google already did it).
"""

import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from src.config import Settings
from src.repositories.email_verification_repository import EmailVerificationRepository
from src.repositories.user_repository import UserRepository
from src.services import auth_emails
from src.services.email.mailer import Mailer
from src.services.session_service import hash_token
from src.utils.background import spawn_background

logger = logging.getLogger(__name__)


class InvalidVerificationTokenError(Exception):
    """Raised for a verification link that is unknown, expired or already used."""


class EmailVerificationService:
    """Sends verification links and honours them."""

    def __init__(
        self,
        users: UserRepository,
        links: EmailVerificationRepository,
        mailer: Mailer,
        settings: Settings,
        commit: Callable[[], Awaitable[None]],
        now: Callable[[], datetime] | None = None,
        spawn: Callable[..., object] = lambda coro, name: spawn_background(coro, name=name),
    ) -> None:
        """Initialize the service. `now` and `spawn` are injectable for tests."""
        self._users, self._links, self._mailer, self._settings, self._commit = users, links, mailer, settings, commit
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._spawn = spawn

    async def _send(self, to: str, message: tuple[str, str]) -> None:
        """Send one email. Never raises."""
        try:
            await self._mailer.send(to, *message)
        except Exception as exc:  # noqa: BLE001
            logger.error("verification email not sent: %s", type(exc).__name__)

    async def send(self, user_id: UUID) -> bool:
        """Email the user a fresh link. Returns False (sending nothing) if already verified or throttled."""
        user = await self._users.get(user_id)
        if user is None or user.email_verified:
            return False
        now = self._now()
        if await self._links.count_since(user_id, now - timedelta(hours=1)) >= self._settings.email_verification_max_per_hour:
            return False
        token = secrets.token_urlsafe(32)
        await self._links.invalidate_unused(user_id, now)
        await self._links.create(user_id, hash_token(token), now + timedelta(hours=self._settings.email_verification_ttl_hours))
        await self._commit()
        link = f"{self._settings.frontend_base_url.rstrip('/')}/?verify_token={token}"
        self._spawn(
            self._send(user.email, auth_emails.verify_email_email(link, self._settings.email_verification_ttl_hours)),
            "verification-email",
        )
        return True

    async def verify(self, token: str) -> None:
        """Mark the address behind a link as verified.

        Raises:
            InvalidVerificationTokenError: Unknown, expired or already used.
        """
        now = self._now()
        user_id = await self._links.consume(hash_token(token), now)
        if user_id is None:
            raise InvalidVerificationTokenError
        await self._users.mark_email_verified(user_id)
        await self._links.invalidate_unused(user_id, now)
        await self._commit()
