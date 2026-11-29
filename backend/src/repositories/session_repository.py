"""Persistence for auth sessions. Stores token hashes only."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update

from src.models.auth import SessionRecord
from src.repositories.base import SQLAlchemyRepository
from src.repositories.orm import SessionRow


class SessionRepository(SQLAlchemyRepository[SessionRow, SessionRecord]):
    """Sessions, looked up by the hash of whichever token was presented."""

    model = SessionRow
    schema = SessionRecord

    async def _one(self, *conditions: object, for_update: bool = False) -> SessionRecord | None:
        query = select(SessionRow).where(*conditions)  # type: ignore[arg-type]
        if for_update:
            query = query.with_for_update()
        row = (await self._session.execute(query)).scalar_one_or_none()
        return self._to_schema(row) if row is not None else None

    async def get_by_access_hash(self, access_hash: str) -> SessionRecord | None:
        """Find the session whose current access token has this hash."""
        return await self._one(SessionRow.access_token_hash == access_hash)

    async def get_by_refresh_hash(self, refresh_hash: str, *, for_update: bool = False) -> SessionRecord | None:
        """Find the session whose current refresh token has this hash.

        Args:
            refresh_hash: SHA-256 of the presented refresh token.
            for_update: Lock the row so two concurrent refreshes cannot both
                rotate from the same token.
        """
        return await self._one(SessionRow.refresh_token_hash == refresh_hash, for_update=for_update)

    async def get_by_previous_refresh_hash(self, refresh_hash: str) -> SessionRecord | None:
        """Find the session that *used to* hold this refresh token (reuse detection)."""
        return await self._one(SessionRow.previous_refresh_token_hash == refresh_hash)

    async def rotate(
        self,
        session_id: UUID,
        *,
        access_hash: str,
        refresh_hash: str,
        access_expires_at: datetime,
        refresh_expires_at: datetime,
    ) -> SessionRecord:
        """Replace a session's tokens, remembering the refresh token it replaces.

        Raises:
            LookupError: No session has that id.
        """
        row = await self._session.get(SessionRow, session_id)
        if row is None:
            raise LookupError(f"No session with id {session_id}")
        row.previous_refresh_token_hash = row.refresh_token_hash
        row.access_token_hash = access_hash
        row.refresh_token_hash = refresh_hash
        row.access_expires_at = access_expires_at
        row.refresh_expires_at = refresh_expires_at
        await self._session.flush()
        await self._session.refresh(row)
        return self._to_schema(row)

    async def revoke_all_for_user(self, user_id: UUID, at: datetime, *, except_id: UUID | None = None) -> int:
        """End every live session of the user, optionally keeping one (the one making the request).

        Returns:
            How many were ended.
        """
        query = update(SessionRow).where(SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None))
        if except_id is not None:
            query = query.where(SessionRow.id != except_id)
        result = await self._session.execute(query.values(revoked_at=at))
        await self._session.flush()
        return int(result.rowcount)

    async def revoke(self, session_id: UUID, at: datetime) -> None:
        """Mark a session revoked. Idempotent: the first revocation time is kept."""
        row = await self._session.get(SessionRow, session_id)
        if row is not None and row.revoked_at is None:
            row.revoked_at = at
            await self._session.flush()
