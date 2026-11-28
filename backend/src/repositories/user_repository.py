"""Persistence for users. The only code that sees `password_hash` at rest."""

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

    async def create(self, *, email: str, password_hash: str) -> UserRecord:
        """Insert a password-based user.

        The insert runs in a savepoint so a unique-constraint violation (two
        concurrent registrations of the same email) rolls back only itself and
        leaves the caller's transaction usable.

        Args:
            email: Already-normalized (lowercased) email.
            password_hash: Argon2id hash of the password.

        Returns:
            The user as persisted.

        Raises:
            DuplicateEmailError: The email is already registered.
        """
        try:
            async with self._session.begin_nested():
                return await self.add(email=email, password_hash=password_hash)
        except IntegrityError as exc:
            if "uq_users_email" in str(exc.orig):
                raise DuplicateEmailError(email) from exc
            raise
