"""Who may use the 18+ tier (S3.1.1).

The rule has one home: a user may enter the intimate tier only if they have a
`verified` row in `age_verifications`. Verification is requested **at the point of
entering the tier, not at signup** (`VISION.md` §4.3), so the cost falls on users who
have shown intent.
"""

from collections.abc import Awaitable, Callable
from uuid import UUID

from src.models.age_verification import AgeVerificationStatus, VerificationStatus
from src.repositories.age_verification_repository import AgeVerificationRepository
from src.services.age_verification.base import AgeVerificationProvider


class AgeVerificationService:
    """Starts checks and answers "is this user verified?"."""

    def __init__(
        self,
        records: AgeVerificationRepository,
        provider: AgeVerificationProvider,
        commit: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the service.

        Args:
            records: Outcome persistence.
            provider: The vendor seam.
            commit: Commits the current transaction.
        """
        self._records = records
        self._provider = provider
        self._commit = commit

    async def is_verified(self, user_id: UUID) -> bool:
        """Whether the user may enter the 18+ tier. Anyone, if no provider is configured, is **not**."""
        return await self._records.is_verified(user_id)

    async def status(self, user_id: UUID) -> AgeVerificationStatus:
        """Describe the user's verification, asking the vendor about a check that is still pending."""
        if await self._records.is_verified(user_id):
            return AgeVerificationStatus(state="verified")
        if not self._provider.available:
            return AgeVerificationStatus(state="unavailable")
        latest = await self._records.latest(user_id)
        if latest is None:
            return AgeVerificationStatus(state="none")
        if latest.status is VerificationStatus.PENDING:
            outcome = await self._provider.check(latest.vendor_ref)
            if outcome is not VerificationStatus.PENDING:
                await self._records.set_status(latest.id, outcome)
                await self._commit()
            return AgeVerificationStatus(state=outcome.value)  # type: ignore[arg-type]
        return AgeVerificationStatus(state=latest.status.value)  # type: ignore[arg-type]

    async def start(self, user_id: UUID) -> AgeVerificationStatus:
        """Begin a check (a no-op if the user is already verified).

        Raises:
            AgeVerificationUnavailableError: No provider is configured.
        """
        if await self._records.is_verified(user_id):
            return AgeVerificationStatus(state="verified")
        started = await self._provider.start(user_id)
        await self._records.add(
            user_id=user_id, vendor=self._provider.name, vendor_ref=started.ref, status=started.status
        )
        await self._commit()
        return AgeVerificationStatus(state=started.status.value, redirect_url=started.redirect_url)  # type: ignore[arg-type]
