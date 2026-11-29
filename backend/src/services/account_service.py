"""Account lifecycle beyond sign-in: deletion (S6.1.1).

Deleting an account is the one irreversible thing a user can do here, so it asks for the password
again (a stolen session must not be enough to destroy someone's account), stops billing first, and
then lets the database remove everything personal. Which tables cascade and which keep a row with
the person unlinked is decided by the foreign keys, not by code here, so a new table cannot be
forgotten: `tests/integration/test_account_deletion.py` lists every table.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

from pydantic import SecretStr

from src.services.auth_service import InvalidCredentialsError, normalize_email
from src.repositories.user_repository import UserRepository
from src.services.billing.service import BillingService
from src.services.password_hasher import PasswordHasher


class AccountService:
    """Deletes accounts."""

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        billing: BillingService,
        commit: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the service.

        Args:
            users: User persistence.
            hasher: Verifies the password.
            billing: Stops subscriptions before the account goes.
            commit: Commits the current transaction.
        """
        self._users = users
        self._hasher = hasher
        self._billing = billing
        self._commit = commit

    async def delete(self, user_id: UUID, *, password: SecretStr | None, confirm_email: str | None) -> None:
        """Permanently delete the account and everything personal in it.

        Args:
            user_id: The signed-in user.
            password: Required for accounts that have one.
            confirm_email: For Google-only accounts (no password): the account's own email, typed again.

        Raises:
            InvalidCredentialsError: The password or email did not match. Nothing is changed.
        """
        user = await self._users.get(user_id)
        if user is None:
            raise InvalidCredentialsError
        if user.password_hash is not None:
            submitted = password.get_secret_value() if password else ""
            if not submitted or not await asyncio.to_thread(self._hasher.verify, user.password_hash, submitted):
                raise InvalidCredentialsError
        elif confirm_email is None or normalize_email(confirm_email) != user.email:
            raise InvalidCredentialsError

        await self._billing.end_for_account_deletion(user_id)
        await self._users.delete(user_id)
        await self._commit()
