"""Forgotten and changed passwords (S6.2.1, S6.2.2).

Rules this exists to keep:

- **A reset link is a bearer secret**: 256 random bits, stored only as a SHA-256 hash, single-use (consumed in one
  atomic statement), short-lived, and replaced by any newer one.
- **Asking for a reset never reveals whether an email has an account**: the same answer, and the email (the slow part)
  is sent in the background so the response time does not give it away either.
- **Changing a password ends every other session**: if the old one was stolen, so were its sessions. The same
  holds for a reset, where the person is signed out of everything and signs in again with the new password.
- **A change is announced by email**, so an unexpected one is noticed.
"""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from pydantic import SecretStr

from src.config import Settings
from src.repositories.password_reset_repository import PasswordResetRepository
from src.repositories.session_repository import SessionRepository
from src.repositories.user_repository import UserRepository
from src.services import auth_emails
from src.services.auth_service import InvalidCredentialsError, normalize_email
from src.services.email.mailer import EmailError, Mailer
from src.services.password_hasher import PasswordHasher
from src.services.session_service import hash_token
from src.utils.background import spawn_background

logger = logging.getLogger(__name__)


class InvalidResetTokenError(Exception):
    """Raised for a reset link that is unknown, expired or already used (one error, so nothing is revealed)."""


class PasswordService:
    """Resets and changes passwords."""

    def __init__(
        self,
        users: UserRepository,
        resets: PasswordResetRepository,
        sessions: SessionRepository,
        hasher: PasswordHasher,
        mailer: Mailer,
        settings: Settings,
        commit: Callable[[], Awaitable[None]],
        now: Callable[[], datetime] | None = None,
        spawn: Callable[..., object] = lambda coro, name: spawn_background(coro, name=name),
    ) -> None:
        """Initialize the service.

        Args:
            users: User persistence.
            resets: Reset-link persistence (hashes only).
            sessions: Used to end sessions.
            hasher: Hashes and verifies passwords.
            mailer: Sends the emails.
            settings: Link lifetime, throttle and the web app's address.
            commit: Commits the current transaction.
            now: Injectable clock, for tests.
            spawn: Starts the email send detached from the request; injectable so tests can run it deterministically.
        """
        self._users, self._resets, self._sessions = users, resets, sessions
        self._hasher, self._mailer, self._settings, self._commit = hasher, mailer, settings, commit
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._spawn = spawn

    # --- emails ------------------------------------------------------------------------------------

    async def _send(self, to: str, message: tuple[str, str]) -> None:
        """Send one email. Never raises: an email problem must not look like an account problem."""
        try:
            await self._mailer.send(to, *message)
        except EmailError as exc:
            logger.error("account email not sent: %s", exc)
        except Exception as exc:  # noqa: BLE001
            logger.error("account email not sent: %s", type(exc).__name__)

    def _send_later(self, to: str, message: tuple[str, str]) -> None:
        self._spawn(self._send(to, message), "account-email")

    # --- forgot password -----------------------------------------------------------------------------

    async def request_reset(self, email: str) -> None:
        """Email a reset link if the address has an account. **Returns the same way either way.**

        An account without a password (Google sign-in) is told so instead of being given a link: a link would let
        whoever controls the mailbox add a password to an account that deliberately has none. More than
        `password_reset_max_per_hour` requests in an hour send nothing further.
        """
        user = await self._users.get_by_email(normalize_email(email))
        if user is None:
            return
        if user.password_hash is None:
            self._send_later(user.email, auth_emails.google_only_email())
            return
        now = self._now()
        if await self._resets.count_since(user.id, now - timedelta(hours=1)) >= self._settings.password_reset_max_per_hour:
            return
        token = secrets.token_urlsafe(32)
        await self._resets.invalidate_unused(user.id, now)
        await self._resets.create(user.id, hash_token(token), now + timedelta(minutes=self._settings.password_reset_ttl_minutes))
        await self._commit()
        link = f"{self._settings.frontend_base_url.rstrip('/')}/?reset_token={token}"
        self._send_later(user.email, auth_emails.reset_link_email(link, self._settings.password_reset_ttl_minutes))

    async def reset(self, token: str, new_password: SecretStr) -> None:
        """Set a new password with a reset link, ending every session of the account.

        Raises:
            InvalidResetTokenError: Unknown, expired or already used. Nothing is changed.
        """
        now = self._now()
        user_id = await self._resets.consume(hash_token(token), now)
        if user_id is None:
            raise InvalidResetTokenError
        await self._set_password(user_id, new_password, keep_session_id=None)
        await self._resets.invalidate_unused(user_id, now)  # any other outstanding link is now pointless
        await self._commit()
        user = await self._users.get(user_id)
        if user is not None:
            self._send_later(user.email, auth_emails.password_changed_email())

    # --- change password / sign out everywhere ---------------------------------------------------------------

    async def change(self, user_id: UUID, current: SecretStr, new: SecretStr, *, access_token: str | None) -> None:
        """Change the password of a signed-in user, keeping only the session making the request.

        Raises:
            InvalidCredentialsError: The current password is wrong (or the account has none). Nothing changes.
        """
        user = await self._users.get(user_id)
        if user is None or user.password_hash is None:
            raise InvalidCredentialsError
        if not await asyncio.to_thread(self._hasher.verify, user.password_hash, current.get_secret_value()):
            raise InvalidCredentialsError
        keep = None
        if access_token:
            session = await self._sessions.get_by_access_hash(hash_token(access_token))
            keep = session.id if session is not None else None
        await self._set_password(user_id, new, keep_session_id=keep)
        await self._commit()
        self._send_later(user.email, auth_emails.password_changed_email())

    async def _set_password(self, user_id: UUID, new: SecretStr, *, keep_session_id: UUID | None) -> None:
        digest = await asyncio.to_thread(self._hasher.hash, new.get_secret_value())
        await self._users.set_password_hash(user_id, digest)
        await self._sessions.revoke_all_for_user(user_id, self._now(), except_id=keep_session_id)

    async def sign_out_everywhere(self, user_id: UUID) -> int:
        """End every session of the user, this one included. Returns how many were ended."""
        ended = await self._sessions.revoke_all_for_user(user_id, self._now())
        await self._commit()
        return ended
