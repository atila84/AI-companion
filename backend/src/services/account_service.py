"""Account lifecycle beyond sign-in: deletion (S6.1.1) and the data export (S6.1.2).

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
from src.models.export import AccountExport
from src.services.account_export import AccountExportService
from src.services.billing.service import BillingService
from src.services.password_hasher import PasswordHasher


class AccountService:
    """Deletes accounts."""

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        billing: BillingService,
        export: AccountExportService,
        commit: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the service.

        Args:
            users: User persistence.
            hasher: Verifies the password.
            billing: Stops subscriptions before the account goes.
            export: Builds the data export.
            commit: Commits the current transaction.
        """
        self._users = users
        self._hasher = hasher
        self._billing = billing
        self._export = export
        self._commit = commit

    async def _reauthenticate(self, user_id: UUID, password: SecretStr | None, confirm_email: str | None) -> None:
        """Prove it is really the account's owner, not just whoever holds a session. Raises `InvalidCredentialsError`."""
        user = await self._users.get(user_id)
        if user is None:
            raise InvalidCredentialsError
        if user.password_hash is not None:
            submitted = password.get_secret_value() if password else ""
            if not submitted or not await asyncio.to_thread(self._hasher.verify, user.password_hash, submitted):
                raise InvalidCredentialsError
        elif confirm_email is None or normalize_email(confirm_email) != user.email:
            raise InvalidCredentialsError

    async def export(self, user_id: UUID, *, password: SecretStr | None, confirm_email: str | None) -> AccountExport:
        """Everything stored about the user, after asking for the password again (the export is the most
        sensitive thing this API can return, so a stolen session alone must not be enough).

        Raises:
            InvalidCredentialsError: The password or email did not match.
        """
        await self._reauthenticate(user_id, password, confirm_email)
        return await self._export.build(user_id)

    async def delete(self, user_id: UUID, *, password: SecretStr | None, confirm_email: str | None) -> None:
        """Permanently delete the account and everything personal in it.

        Args:
            user_id: The signed-in user.
            password: Required for accounts that have one.
            confirm_email: For Google-only accounts (no password): the account's own email, typed again.

        Raises:
            InvalidCredentialsError: The password or email did not match. Nothing is changed.
        """
        await self._reauthenticate(user_id, password, confirm_email)

        await self._billing.end_for_account_deletion(user_id)
        await self._users.delete(user_id)
        await self._commit()
