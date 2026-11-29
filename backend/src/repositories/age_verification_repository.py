"""Persistence for age-verification outcomes."""

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from src.models.age_verification import AgeVerificationRecord, VerificationStatus
from src.repositories.orm import AgeVerificationRow


class AgeVerificationRepository:
    """A user's verification attempts."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize the repository.

        Args:
            session: The session to read and write through.
        """
        self._session = session

    async def add(self, *, user_id: UUID, vendor: str, vendor_ref: str, status: VerificationStatus) -> AgeVerificationRecord:
        """Record that a check was started (and, if the provider decided at once, its outcome)."""
        row = AgeVerificationRow(
            user_id=user_id,
            vendor=vendor,
            vendor_ref=vendor_ref,
            status=status.value,
            verified_at=func.clock_timestamp() if status is VerificationStatus.VERIFIED else None,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return AgeVerificationRecord.model_validate(row)

    async def is_verified(self, user_id: UUID) -> bool:
        """Whether the user has at least one passed check."""
        result = await self._session.execute(
            select(AgeVerificationRow.id)
            .where(AgeVerificationRow.user_id == user_id, AgeVerificationRow.status == VerificationStatus.VERIFIED.value)
            .limit(1)
        )
        return result.first() is not None

    async def list_for_user(self, user_id: UUID) -> list[AgeVerificationRecord]:
        """All of the user's attempts, oldest first (for the data export)."""
        result = await self._session.execute(
            select(AgeVerificationRow).where(AgeVerificationRow.user_id == user_id).order_by(AgeVerificationRow.created_at)
        )
        return [AgeVerificationRecord.model_validate(r) for r in result.scalars().all()]

    async def latest(self, user_id: UUID) -> AgeVerificationRecord | None:
        """The user's most recent attempt, or `None`."""
        result = await self._session.execute(
            select(AgeVerificationRow)
            .where(AgeVerificationRow.user_id == user_id)
            .order_by(AgeVerificationRow.created_at.desc())
            .limit(1)
        )
        row = result.scalar_one_or_none()
        return AgeVerificationRecord.model_validate(row) if row else None

    async def set_status(self, record_id: UUID, status: VerificationStatus) -> None:
        """Record a pending check's outcome."""
        await self._session.execute(
            update(AgeVerificationRow)
            .where(AgeVerificationRow.id == record_id)
            .values(
                status=status.value,
                verified_at=func.clock_timestamp() if status is VerificationStatus.VERIFIED else None,
            )
        )
        await self._session.flush()
