"""Server-side sessions (S1.2.3): issue, authenticate, rotate, revoke.

Tokens are opaque random strings, stored only as SHA-256 hashes (they carry 256
bits of entropy, so a fast hash is sufficient; Argon2 would add cost for no
gain). Because every request is checked against the database, logout and
reuse-detection take effect immediately, which a stateless JWT cannot offer
without a blocklist.

Rotation: each refresh replaces both tokens and remembers the old refresh hash.
Presenting a rotated-out refresh token means someone kept a copy, so the whole
session is revoked. Known trade-off: two browser tabs refreshing at the same
instant look like reuse and end the session, so clients should single-flight
their refresh calls.
"""

import asyncio
import hashlib
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from pydantic import SecretStr

from src.models.auth import SessionRecord, SessionTokens, UserPublic
from src.repositories.session_repository import SessionRepository
from src.repositories.user_repository import UserRepository

Clock = Callable[[], datetime]


class InvalidSessionError(Exception):
    """Raised when a token is unknown, expired or revoked. Deliberately vague."""


class TokenReuseError(InvalidSessionError):
    """Raised when a refresh token that was already rotated is presented again."""


def hash_token(token: str) -> str:
    """Return the storage form of a token: lowercase hex SHA-256."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SessionService:
    """Owns the lifecycle of auth sessions and their transactions."""

    def __init__(
        self,
        sessions: SessionRepository,
        users: UserRepository,
        commit: Callable[[], Awaitable[None]],
        access_ttl: timedelta,
        refresh_ttl: timedelta,
        clock: Clock = _utcnow,
    ) -> None:
        """Initialize the service.

        Args:
            sessions: Session persistence.
            users: User persistence, to resolve a session's owner.
            commit: Commits the current transaction.
            access_ttl: Access token lifetime.
            refresh_ttl: Refresh token (and session) lifetime.
            clock: Source of "now"; injectable so expiry is testable.
        """
        self._sessions = sessions
        self._users = users
        self._commit = commit
        self._access_ttl = access_ttl
        self._refresh_ttl = refresh_ttl
        self._clock = clock

    def _mint(self) -> tuple[SessionTokens, str, str]:
        now = self._clock()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        tokens = SessionTokens(
            access_token=SecretStr(access),
            refresh_token=SecretStr(refresh),
            csrf_token=secrets.token_urlsafe(32),
            access_expires_at=now + self._access_ttl,
            refresh_expires_at=now + self._refresh_ttl,
        )
        return tokens, hash_token(access), hash_token(refresh)

    async def issue(self, user_id: UUID) -> SessionTokens:
        """Start a new session for a user who has just proven who they are.

        Args:
            user_id: The authenticated user.

        Returns:
            The credentials to put in cookies.
        """
        tokens, access_hash, refresh_hash = self._mint()
        await self._sessions.add(
            user_id=user_id,
            access_token_hash=access_hash,
            refresh_token_hash=refresh_hash,
            access_expires_at=tokens.access_expires_at,
            refresh_expires_at=tokens.refresh_expires_at,
        )
        await self._commit()
        return tokens

    async def authenticate(self, access_token: str) -> UserPublic:
        """Resolve an access token to its user.

        Args:
            access_token: Token from the access cookie.

        Returns:
            The signed-in user.

        Raises:
            InvalidSessionError: Unknown, expired or revoked token.
        """
        session = await self._sessions.get_by_access_hash(hash_token(access_token))
        if session is None or session.revoked_at is not None or session.access_expires_at <= self._clock():
            raise InvalidSessionError("invalid access token")
        user = await self._users.get(session.user_id)
        if user is None:  # pragma: no cover - sessions cascade-delete with their user
            raise InvalidSessionError("user no longer exists")
        return UserPublic.model_validate(user, from_attributes=True)

    async def refresh(self, refresh_token: str) -> SessionTokens:
        """Exchange a refresh token for a new token pair, invalidating the old one.

        Args:
            refresh_token: Token from the refresh cookie.

        Returns:
            New credentials to put in cookies.

        Raises:
            TokenReuseError: The token was already rotated; the session is now revoked.
            InvalidSessionError: Unknown, expired or revoked token.
        """
        presented = hash_token(refresh_token)
        session = await self._sessions.get_by_refresh_hash(presented, for_update=True)

        if session is None:
            stolen = await self._sessions.get_by_previous_refresh_hash(presented)
            if stolen is not None:
                await self._sessions.revoke(stolen.id, self._clock())
                await self._commit()  # the revocation must stick even though we raise
                raise TokenReuseError("refresh token reuse detected")
            raise InvalidSessionError("invalid refresh token")

        if session.revoked_at is not None or session.refresh_expires_at <= self._clock():
            raise InvalidSessionError("session expired or revoked")

        tokens, access_hash, refresh_hash = self._mint()
        await self._sessions.rotate(
            session.id,
            access_hash=access_hash,
            refresh_hash=refresh_hash,
            access_expires_at=tokens.access_expires_at,
            refresh_expires_at=tokens.refresh_expires_at,
        )
        await self._commit()
        return tokens

    async def revoke(self, *tokens: str | None) -> None:
        """End the session that any of the given tokens belongs to.

        Idempotent and silent about unknown tokens, so logout always succeeds
        from the client's point of view.

        Args:
            *tokens: Access and/or refresh tokens from the request's cookies.
        """
        found: dict[UUID, SessionRecord] = {}
        for token in filter(None, tokens):
            digest = hash_token(token)
            for session in (
                await self._sessions.get_by_access_hash(digest),
                await self._sessions.get_by_refresh_hash(digest),
            ):
                if session is not None:
                    found[session.id] = session
        for session_id in found:
            await self._sessions.revoke(session_id, self._clock())
        if found:
            await self._commit()
