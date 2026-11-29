"""Persistence for users. The only code that sees `password_hash` at rest."""

from datetime import datetime
from uuid import UUID

from sqlalchemy.sql import func
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.models.auth import UserRecord
from src.repositories.base import SQLAlchemyRepository
from src.repositories.orm import UserRow


class DuplicateEmailError(Exception):
    """Raised when inserting a user whose email is already registered."""

    def __init__(self, email: str) -> None:
        super().__init__(f"A user with email {email!r} already exists")
        self.email = email


class UserRepository(SQLAlchemyRepository[UserRow, UserRecord]):
    """Users, keyed by UUID and looked up by normalized email."""

    model = UserRow
    schema = UserRecord

    async def get_by_email(self, email: str) -> UserRecord | None:
        """Find a user by email.

        Args:
            email: Already-normalized (lowercased) email.

        Returns:
            The user, or `None`.
        """
        result = await self._session.execute(select(UserRow).where(UserRow.email == email))
        row = result.scalar_one_or_none()
        return self._to_schema(row) if row is not None else None

    async def get_by_google_sub(self, google_sub: str) -> UserRecord | None:
        """Find a user by their Google account id.

        Args:
            google_sub: Google's stable `sub` claim.

        Returns:
            The user, or `None`.
        """
        result = await self._session.execute(select(UserRow).where(UserRow.google_sub == google_sub))
        row = result.scalar_one_or_none()
        return self._to_schema(row) if row is not None else None

    async def create(
        self, *, email: str, password_hash: str | None = None, google_sub: str | None = None
    ) -> UserRecord:
        """Insert a user.

        The insert runs in a savepoint so a unique-constraint violation (two
        concurrent registrations of the same email) rolls back only itself and
        leaves the caller's transaction usable.

        Args:
            email: Already-normalized (lowercased) email.
            password_hash: Argon2id hash, or `None` for a Google-only account.
            google_sub: Google account id, or `None` for a password account.

        Returns:
            The user as persisted.

        Raises:
            DuplicateEmailError: The email is already registered.
        """
        try:
            async with self._session.begin_nested():
                return await self.add(email=email, password_hash=password_hash, google_sub=google_sub)
        except IntegrityError as exc:
            if "uq_users_email" in str(exc.orig):
                raise DuplicateEmailError(email) from exc
            raise

    async def mark_email_verified(self, user_id: UUID) -> None:
        """Record that the user owns their address. Idempotent: the first time wins."""
        row = await self._session.get(UserRow, user_id)
        if row is None:
            raise LookupError(f"No user with id {user_id}")
        if row.email_verified_at is None:
            row.email_verified_at = func.clock_timestamp()
            await self._session.flush()

    async def record_terms(self, user_id: UUID, version: str) -> None:
        """Record that the user accepted `version` of the Terms and Privacy Policy, now."""
        row = await self._session.get(UserRow, user_id)
        if row is None:
            raise LookupError(f"No user with id {user_id}")
        row.terms_version, row.terms_accepted_at = version, func.clock_timestamp()
        await self._session.flush()

    async def terms_of(self, user_id: UUID) -> tuple[str | None, datetime | None]:
        """The version the user accepted and when, or `(None, None)`."""
        row = await self._session.get(UserRow, user_id)
        return (row.terms_version, row.terms_accepted_at) if row else (None, None)

    async def set_password_hash(self, user_id: UUID, password_hash: str) -> None:
        """Replace the user's password hash.

        Raises:
            LookupError: No user has that id.
        """
        row = await self._session.get(UserRow, user_id)
        if row is None:
            raise LookupError(f"No user with id {user_id}")
        row.password_hash = password_hash
        await self._session.flush()

    async def link_google_account(self, user_id: UUID, google_sub: str) -> UserRecord:
        """Attach a Google identity to an existing user and clear their password.

        The password is cleared deliberately. Without email verification,
        anyone can register a victim's address with a password of their own;
        when the real owner later proves ownership through Google, keeping
        that password would leave the attacker with a working login.

        Args:
            user_id: The user to update.
            google_sub: Google's stable `sub` claim.

        Returns:
            The updated user.

        Raises:
            LookupError: No user has that id.
        """
        row = await self._session.get(UserRow, user_id)
        if row is None:
            raise LookupError(f"No user with id {user_id}")
        row.google_sub = google_sub
        row.password_hash = None
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_schema(row)
