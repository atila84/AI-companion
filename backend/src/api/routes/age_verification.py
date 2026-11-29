"""Age-verification routes (S3.1.1)."""

from fastapi import APIRouter, Depends, HTTPException, status

from src.api.cookies import require_csrf
from src.api.deps import get_age_verification_service, get_current_user
from src.models.age_verification import AgeVerificationStatus
from src.models.auth import UserPublic
from src.services.age_verification.base import AgeVerificationUnavailableError
from src.services.age_verification.service import AgeVerificationService

router = APIRouter(prefix="/api/age-verification", tags=["age verification"])


@router.get("")
async def get_status(
    user: UserPublic = Depends(get_current_user),
    service: AgeVerificationService = Depends(get_age_verification_service),
) -> AgeVerificationStatus:
    """Where the signed-in user stands: `unavailable`, `none`, `pending`, `verified` or `failed`."""
    return await service.status(user.id)


@router.post("", dependencies=[Depends(require_csrf)])
async def start_verification(
    user: UserPublic = Depends(get_current_user),
    service: AgeVerificationService = Depends(get_age_verification_service),
) -> AgeVerificationStatus:
    """Begin an age check. Send the user to `redirect_url` if one is returned. 503 if no provider is configured."""
    try:
        return await service.start(user.id)
    except AgeVerificationUnavailableError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "age_verification_unavailable") from None
