"""Account routes. Only registration exists so far (S1.2.1)."""

from fastapi import APIRouter, Depends, HTTPException, status

from src.api.deps import get_auth_rate_limiter, get_auth_service
from src.api.rate_limit import RateLimiter
from src.models.auth import RegisterRequest, UserPublic
from src.services.auth_service import AuthService, EmailAlreadyRegisteredError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    service: AuthService = Depends(get_auth_service),
    _: None = Depends(get_auth_rate_limiter),
) -> UserPublic:
    """Create an account.

    Returns 409 for an email that is already registered. That reveals account
    existence to a caller; it is an accepted trade-off (S1.2.1) in exchange for
    a clear error, mitigated by the rate limit on this route.

    Args:
        body: Email and password.
        service: Injected account service.
        _: Rate-limit dependency; raises 429 itself when exceeded.

    Returns:
        The created user (never the password or its hash).

    Raises:
        HTTPException: 409 if the email is already registered.
    """
    try:
        return await service.register(body)
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists"
        ) from None
