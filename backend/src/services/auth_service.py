"""Account registration (S1.2.1).

Login, logout and token refresh arrive with S1.2.3, which owns session design.
"""

import asyncio
from collections.abc import Awaitable, Callable

from src.models.auth import RegisterRequest, UserPublic
from src.repositories.user_repository import DuplicateEmailError, UserRepository
from src.services.password_hasher import PasswordHasher


class EmailAlreadyRegisteredError(Exception):
    """Raised when registering an email that already has an account."""


def normalize_email(email: str) -> str:
    """Canonicalize an email for storage and lookup.

    Args:
        email: Email as typed.

    Returns:
        Stripped and lowercased. (Domains are case-insensitive and local parts
        are case-insensitive in practice; treating them as such prevents
        `A@x.com` and `a@x.com` becoming two accounts.)
    """
    return email.strip().lower()


class AuthService:
    """Creates accounts.

    The service owns the transaction: repositories only flush (see
    `repositories/base.py`), so `commit` is injected rather than reaching for
    a session, which would pull SQLAlchemy into this layer.
    """

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        commit: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the service.

        Args:
            users: User persistence.
            hasher: Password hashing strategy.
            commit: Commits the current transaction.
        """
        self._users = users
        self._hasher = hasher
        self._commit = commit

    async def register(self, request: RegisterRequest) -> UserPublic:
        """Create an account from an email and password.

        Args:
            request: Validated registration details.

        Returns:
            The new user, without any credential data.

        Raises:
            EmailAlreadyRegisteredError: The email already has an account.
        """
        email = normalize_email(request.email)

        if await self._users.get_by_email(email) is not None:
            raise EmailAlreadyRegisteredError(email)

        # Argon2 is deliberately slow (tens of ms of CPU); run it off the event
        # loop so one registration does not stall every in-flight chat stream.
        password_hash = await asyncio.to_thread(self._hasher.hash, request.password.get_secret_value())

        try:
            record = await self._users.create(email=email, password_hash=password_hash)
        except DuplicateEmailError as exc:
            # Lost a race with a concurrent registration of the same email.
            raise EmailAlreadyRegisteredError(email) from exc

        await self._commit()
        return UserPublic.model_validate(record, from_attributes=True)
