"""Persistence for email-verification links. Only token hashes are stored."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.repositories.orm import EmailVerificationRow


class EmailVerificationRepository:
    """Verification links. Flushes, never commits."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to use.
        """
        self._session = session

    async def create(self, user_id: UUID, token_hash: str, expires_at: datetime) -> None:
        """Store a new link's hash."""
        self._session.add(EmailVerificationRow(user_id=user_id, token_hash=token_hash, expires_at=expires_at))
        await self._session.flush()

    async def invalidate_unused(self, user_id: UUID, now: datetime) -> None:
        """Make every outstanding link of the user unusable (a newer one replaces them)."""
        await self._session.execute(
            update(EmailVerificationRow).where(EmailVerificationRow.user_id == user_id, EmailVerificationRow.used_at.is_(None)).values(used_at=now)
        )
        await self._session.flush()

    async def count_since(self, user_id: UUID, since: datetime) -> int:
        """How many links were sent to the user since `since` (for the per-account throttle)."""
        return int(
            (
                await self._session.execute(
                    select(func.count()).select_from(EmailVerificationRow).where(
                        EmailVerificationRow.user_id == user_id, EmailVerificationRow.created_at >= since
                    )
                )
            ).scalar()
            or 0
        )

    async def consume(self, token_hash: str, now: datetime) -> UUID | None:
        """Use a link **exactly once**: returns the user it belongs to, or `None` if it is unknown, expired or used.

        One `UPDATE ... WHERE used_at IS NULL AND expires_at > now RETURNING`, so two requests racing with the same
        link cannot both succeed.
        """
        result = await self._session.execute(
            update(EmailVerificationRow)
            .where(EmailVerificationRow.token_hash == token_hash, EmailVerificationRow.used_at.is_(None), EmailVerificationRow.expires_at > now)
            .values(used_at=now)
            .returning(EmailVerificationRow.user_id)
        )
        user_id = result.scalar_one_or_none()
        await self._session.flush()
        return user_id
