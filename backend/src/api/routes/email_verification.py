"""Email verification routes (S6.6.1)."""

from fastapi import APIRouter, Depends, HTTPException, Response, status

from src.api.cookies import require_csrf
from src.api.deps import get_auth_rate_limiter, get_current_user, get_email_verification_service
from src.models.auth import UserPublic, VerifyEmailRequest
from src.services.email_verification_service import EmailVerificationService, InvalidVerificationTokenError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/verify-email", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_auth_rate_limiter)])
async def verify_email(body: VerifyEmailRequest, service: EmailVerificationService = Depends(get_email_verification_service)) -> Response:
    """Confirm an address with the emailed link (works once). 400 for a link that is unknown, expired or used."""
    try:
        await service.verify(body.token)
    except InvalidVerificationTokenError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_or_expired_link") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(require_csrf), Depends(get_auth_rate_limiter)])
async def resend_verification(
    user: UserPublic = Depends(get_current_user), service: EmailVerificationService = Depends(get_email_verification_service)
) -> dict[str, str]:
    """Send the signed-in user a new link. The answer is the same whether or not one was sent (throttled or done)."""
    await service.send(user.id)
    return {"detail": "If your address still needs confirming, we have sent a link."}
