"""Account routes: registration, Google sign-in, and session login/refresh/logout."""

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse

from src.api.cookies import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    clear_session_cookies,
    require_csrf,
    set_session_cookies,
)
from src.api.deps import (
    get_email_verification_service,
    get_auth_rate_limiter,
    get_auth_service,
    get_current_user,
    get_google_client,
    get_session_service,
)
from src.config import Settings, get_settings
from src.models.auth import LoginRequest, RegisterRequest, UserPublic
from src.services.email_verification_service import EmailVerificationService
from src.services.auth_service import (
    AuthService,
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    UnverifiedGoogleEmailError,
)
from src.services.session_service import InvalidSessionError, SessionService
from src.services.google_identity import GoogleAuthError, GoogleOAuthClient, pkce_challenge

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    sessions: SessionService = Depends(get_session_service),
    settings: Settings = Depends(get_settings),
    verification: EmailVerificationService = Depends(get_email_verification_service),
    _: None = Depends(get_auth_rate_limiter),
) -> UserPublic:
    """Create an account.

    Returns 409 for an email that is already registered. That reveals account
    existence to a caller; it is an accepted trade-off (S1.2.1) in exchange for
    a clear error, mitigated by the rate limit on this route.

    Also signs the new user in (session cookies), so the client needs no
    separate login round trip.

    Args:
        body: Email and password.
        response: Used to set the session cookies.
        service: Injected account service.
        sessions: Injected session service.
        settings: Application settings.
        _: Rate-limit dependency; raises 429 itself when exceeded.

    Returns:
        The created user (never the password or its hash).

    Raises:
        HTTPException: 409 if the email is already registered.
    """
    from src.api.routes.legal import LEGAL_VERSION  # local: legal.py imports deps, which this module is imported by

    if body.accepted_terms_version is not None and body.accepted_terms_version != LEGAL_VERSION:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "terms_version_outdated")
    if settings.app_env == "production" and body.accepted_terms_version is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "terms_not_accepted")
    try:
        user = await service.register(body)
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists"
        ) from None
    if body.accepted_terms_version is not None:
        await service.record_terms(user.id, body.accepted_terms_version)
    await verification.send(user.id)
    set_session_cookies(response, await sessions.issue(user.id), settings.auth_cookie_secure)
    return user


@router.post("/login")
async def login(
    body: LoginRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    sessions: SessionService = Depends(get_session_service),
    settings: Settings = Depends(get_settings),
    _: None = Depends(get_auth_rate_limiter),
) -> UserPublic:
    """Sign in with email and password.

    Args:
        body: Submitted credentials.
        response: Used to set the session cookies.
        service: Injected account service.
        sessions: Injected session service.
        settings: Application settings.
        _: Rate-limit dependency.

    Returns:
        The signed-in user; session cookies are set on the response.

    Raises:
        HTTPException: 401 for any credential failure, with one message for all causes.
    """
    try:
        user = await service.login(body)
    except InvalidCredentialsError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password") from None
    set_session_cookies(response, await sessions.issue(user.id), settings.auth_cookie_secure)
    return user


@router.post("/refresh", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def refresh(
    request: Request,
    sessions: SessionService = Depends(get_session_service),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Rotate the session's tokens using the refresh cookie.

    Requires the CSRF header. A refresh token that was already rotated is
    treated as stolen and ends the session. On any failure the cookies are
    cleared on the 401 itself, or the browser would keep resending dead ones.

    Args:
        request: The incoming request (for the refresh cookie).
        sessions: Injected session service.
        settings: Application settings.

    Returns:
        204 with new cookies, or 401 with cleared cookies.
    """
    token = request.cookies.get(REFRESH_COOKIE)
    try:
        if not token:
            raise InvalidSessionError("no refresh cookie")
        tokens = await sessions.refresh(token)
    except InvalidSessionError:
        failed = JSONResponse(
            {"detail": "Session expired; please sign in again"}, status_code=status.HTTP_401_UNAUTHORIZED
        )
        clear_session_cookies(failed)
        return failed
    ok = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_session_cookies(ok, tokens, settings.auth_cookie_secure)
    return ok


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
async def logout(
    request: Request,
    response: Response,
    sessions: SessionService = Depends(get_session_service),
) -> None:
    """End the session server-side and clear its cookies.

    Idempotent: signing out when already signed out succeeds.

    Args:
        request: The incoming request (for the session cookies).
        response: Used to clear the cookies.
        sessions: Injected session service.
    """
    await sessions.revoke(request.cookies.get(ACCESS_COOKIE), request.cookies.get(REFRESH_COOKIE))
    clear_session_cookies(response)


@router.get("/me")
async def me(user: UserPublic = Depends(get_current_user)) -> UserPublic:
    """Return the signed-in user, or 401. The simplest proof a session works."""
    return user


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
    response: Response,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    google: GoogleOAuthClient = Depends(get_google_client),
    service: AuthService = Depends(get_auth_service),
    sessions: SessionService = Depends(get_session_service),
    settings: Settings = Depends(get_settings),
    _: None = Depends(get_auth_rate_limiter),
) -> UserPublic:
    """Finish Google sign-in: verify state, exchange the code, find/link/create the user.

    Starts a session (cookies) and returns the user as JSON. Redirecting back
    to the frontend instead belongs with the frontend auth UI.

    Args:
        request: The incoming request (for the OAuth cookies).
        response: Used to set the session cookies.
        code: Authorization code from Google.
        state: CSRF token echoed by Google.
        error: Set by Google when the user declined consent.
        google: Injected Google client.
        service: Injected account service.
        sessions: Injected session service.
        settings: Application settings.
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
        user = await service.sign_in_with_google(identity)
    except UnverifiedGoogleEmailError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your Google email address is not verified"
        ) from None
    set_session_cookies(response, await sessions.issue(user.id), settings.auth_cookie_secure)
    return user
