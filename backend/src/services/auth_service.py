"""Account creation: email + password (S1.2.1) and Google sign-in (S1.2.2).

Issuing sessions (login, logout, refresh) arrives with S1.2.3, which owns session design.
"""

import asyncio
from collections.abc import Awaitable, Callable

from src.models.auth import LoginRequest, RegisterRequest, UserPublic
from src.repositories.user_repository import DuplicateEmailError, UserRepository
from src.services.google_identity import GoogleIdentity
from src.services.password_hasher import PasswordHasher


class EmailAlreadyRegisteredError(Exception):
    """Raised when registering an email that already has an account."""


class InvalidCredentialsError(Exception):
    """Raised for a wrong password or unknown email. Deliberately indistinguishable."""


class UnverifiedGoogleEmailError(Exception):
    """Raised when Google has not verified the email on the signing-in account.

    Linking on an unverified email would let anyone claim an address they do
    not own, so such identities are refused outright.
    """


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

    async def record_terms(self, user_id, version: str) -> None:  # noqa: ANN001
        """Record that a new user accepted `version` of the Terms and Privacy Policy at sign-up."""
        await self._users.record_terms(user_id, version)
        await self._commit()

    async def sign_in_with_google(self, identity: GoogleIdentity) -> UserPublic:
        """Find, link or create the account for a Google identity, and mark its address verified (Google did)."""
        user = await self._resolve_google(identity)
        if not user.email_verified:
            await self._users.mark_email_verified(user.id)
            await self._commit()
            user = user.model_copy(update={"email_verified": True})
        return user

    async def _resolve_google(self, identity: GoogleIdentity) -> UserPublic:
        """Find, link or create the account for a Google identity.

        In order:

        1. A user already linked to this Google `sub` is returned as is.
        2. A user with the same (Google-verified) email gets the identity
           linked, and their password cleared. See
           `UserRepository.link_google_account` for why.
        3. Otherwise a new password-less account is created.

        Args:
            identity: Claims from Google.

        Returns:
            The user, without any credential data.

        Raises:
            UnverifiedGoogleEmailError: Google has not verified the email.
        """
        if not identity.email_verified:
            raise UnverifiedGoogleEmailError(identity.email)
        email = normalize_email(identity.email)

        existing = await self._users.get_by_google_sub(identity.sub)
        if existing is not None:
            return UserPublic.model_validate(existing, from_attributes=True)

        by_email = await self._users.get_by_email(email)
        if by_email is None:
            try:
                record = await self._users.create(email=email, google_sub=identity.sub)
            except DuplicateEmailError:
                # Lost a race with a concurrent signup for this email: link to it instead.
                by_email = await self._users.get_by_email(email)
                if by_email is None:  # pragma: no cover - the row cannot vanish mid-transaction
                    raise
                record = await self._users.link_google_account(by_email.id, identity.sub)
        else:
            record = await self._users.link_google_account(by_email.id, identity.sub)

        await self._users.mark_email_verified(record.id)  # Google verified it; same transaction as the create/link
        await self._commit()
        return UserPublic.model_validate(record, from_attributes=True).model_copy(update={"email_verified": True})

    async def login(self, request: LoginRequest) -> UserPublic:
        """Check an email and password.

        Unknown emails and Google-only accounts (no password) take the same
        time as a wrong password and raise the same error, so neither timing
        nor message reveals whether an account exists.

        Args:
            request: Submitted credentials.

        Returns:
            The authenticated user.

        Raises:
            InvalidCredentialsError: Wrong password, unknown email, or no password set.
        """
        password = request.password.get_secret_value()
        user = await self._users.get_by_email(normalize_email(request.email))

        if user is None or user.password_hash is None:
            await asyncio.to_thread(self._hasher.burn, password)
            raise InvalidCredentialsError

        if not await asyncio.to_thread(self._hasher.verify, user.password_hash, password):
            raise InvalidCredentialsError
        return UserPublic.model_validate(user, from_attributes=True)
