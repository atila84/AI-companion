"""Password routes (S6.2): forgot, reset, change, and sign out everywhere."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from src.api.cookies import ACCESS_COOKIE, clear_session_cookies, require_csrf
from src.api.deps import get_auth_rate_limiter, get_current_user, get_password_service
from src.models.auth import ChangePasswordRequest, ForgotPasswordRequest, ResetPasswordRequest, UserPublic
from src.services.auth_service import InvalidCredentialsError
from src.services.password_service import InvalidResetTokenError, PasswordService

router = APIRouter(prefix="/api/auth", tags=["auth"])

_ASKED = {"detail": "If that address has an account, we have sent it a link."}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(get_auth_rate_limiter)])
async def forgot_password(body: ForgotPasswordRequest, service: PasswordService = Depends(get_password_service)) -> dict[str, str]:
    """Email a password-reset link. **The answer is identical whether or not the address has an account**, and the
    email is sent in the background, so neither the response nor its timing reveals which. Rate limited."""
    await service.request_reset(str(body.email))
    return _ASKED


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_auth_rate_limiter)])
async def reset_password(body: ResetPasswordRequest, service: PasswordService = Depends(get_password_service)) -> Response:
    """Choose a new password with an emailed link. The link works once; every session of the account is ended, so the
    person signs in again with the new password. 400 for a link that is unknown, expired or used (all the same)."""
    try:
        await service.reset(body.token, body.new_password)
    except InvalidResetTokenError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_or_expired_link") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/change-password", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf), Depends(get_auth_rate_limiter)],
)
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    user: UserPublic = Depends(get_current_user),
    service: PasswordService = Depends(get_password_service),
) -> Response:
    """Change the password of the signed-in user. Every other session is ended; this one stays. 403 if the current
    password is wrong (nothing changes)."""
    try:
        await service.change(
            user.id, body.current_password, body.new_password, access_token=request.cookies.get(ACCESS_COOKIE)
        )
    except InvalidCredentialsError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid_credentials") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout-everywhere", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def logout_everywhere(
    user: UserPublic = Depends(get_current_user), service: PasswordService = Depends(get_password_service)
) -> Response:
    """End every session of the signed-in user on every device, this one included."""
    await service.sign_out_everywhere(user.id)
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(out)
    return out
