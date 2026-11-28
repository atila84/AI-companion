"""Account routes: registration (S1.2.1) and Google sign-in (S1.2.2). Login/logout/refresh: S1.2.3."""

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from src.api.deps import get_auth_rate_limiter, get_auth_service, get_google_client
from src.config import Settings, get_settings
from src.models.auth import RegisterRequest, UserPublic
from src.services.auth_service import (
    AuthService,
    EmailAlreadyRegisteredError,
    UnverifiedGoogleEmailError,
)
from src.services.google_identity import GoogleAuthError, GoogleOAuthClient, pkce_challenge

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


# --- Google sign-in (S1.2.2) --------------------------------------------

STATE_COOKIE = "g_oauth_state"
VERIFIER_COOKIE = "g_oauth_verifier"
#: Long enough to finish a consent screen, short enough not to linger.
OAUTH_COOKIE_MAX_AGE_SECONDS = 600


@router.get("/google/start")
async def google_start(
    google: GoogleOAuthClient = Depends(get_google_client),
    settings: Settings = Depends(get_settings),
    _: None = Depends(get_auth_rate_limiter),
) -> RedirectResponse:
    """Begin Google sign-in by redirecting the browser to Google's consent screen.

    Sets two short-lived httpOnly cookies: a CSRF `state` (echoed back by
    Google and compared on return) and the PKCE verifier. `SameSite=Lax` is
    required, since Google returns the user via a cross-site top-level redirect.

    Args:
        google: Injected Google client (503 if sign-in is not configured).
        settings: Application settings.
        _: Rate-limit dependency.

    Returns:
        A redirect to Google.
    """
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    response = RedirectResponse(google.authorization_url(state, pkce_challenge(verifier)))
    for name, value in ((STATE_COOKIE, state), (VERIFIER_COOKIE, verifier)):
        response.set_cookie(
            name,
            value,
            max_age=OAUTH_COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=settings.auth_cookie_secure,
            path="/api/auth/google",
        )
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    google: GoogleOAuthClient = Depends(get_google_client),
    service: AuthService = Depends(get_auth_service),
    _: None = Depends(get_auth_rate_limiter),
) -> UserPublic:
    """Finish Google sign-in: verify state, exchange the code, find/link/create the user.

    Interim behavior: returns the user as JSON. S1.2.3 will issue the session
    here instead.

    Args:
        request: The incoming request (for the OAuth cookies).
        code: Authorization code from Google.
        state: CSRF token echoed by Google.
        error: Set by Google when the user declined consent.
        google: Injected Google client.
        service: Injected account service.
        _: Rate-limit dependency.

    Returns:
        The signed-in user.

    Raises:
        HTTPException: 400 on a declined, malformed or forged callback; 403 if
            Google has not verified the email; 502 if Google fails.
    """
    expected_state = request.cookies.get(STATE_COOKIE)
    verifier = request.cookies.get(VERIFIER_COOKIE)

    if error is not None or not code or not state:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Google sign-in was cancelled or incomplete")
    if not expected_state or not verifier or not secrets.compare_digest(state, expected_state):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid sign-in state; please try again")

    try:
        identity = await google.fetch_identity(code, verifier)
    except GoogleAuthError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Google sign-in failed") from None

    try:
        return await service.sign_in_with_google(identity)
    except UnverifiedGoogleEmailError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your Google email address is not verified"
        ) from None
