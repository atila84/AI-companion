"""Session cookies and the CSRF check (S1.2.3).

- `access_token`: httpOnly, sent on every request.
- `refresh_token`: httpOnly and scoped to `/api/auth`, so it travels only to the
  endpoints that can use it, never with ordinary API calls.
- `csrf_token`: deliberately readable by JavaScript. State-changing auth
  requests must echo it in the `X-CSRF-Token` header (double submit): a
  cross-site attacker can make the browser *send* cookies but cannot *read* this
  one, so cannot supply the header. `SameSite=Lax` on all three is the second layer.

Login and register need no CSRF token: there is no session cookie yet for a
forged request to ride on.
"""

import secrets

from fastapi import HTTPException, Request, Response, status

from src.models.auth import SessionTokens

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
REFRESH_COOKIE_PATH = "/api/auth"


def set_session_cookies(response: Response, tokens: SessionTokens, secure: bool) -> None:
    """Attach all three session cookies to a response.

    Args:
        response: Response to modify.
        tokens: Freshly issued credentials.
        secure: Whether to set the `Secure` flag (true for any https deployment).
    """
    common = {"samesite": "lax", "secure": secure}
    # Cookie lifetimes mirror the server-side expiry, so the browser forgets them in step.
    response.set_cookie(
        ACCESS_COOKIE, tokens.access_token.get_secret_value(), httponly=True, path="/",
        expires=tokens.access_expires_at, **common,  # type: ignore[arg-type]
    )
    response.set_cookie(
        REFRESH_COOKIE, tokens.refresh_token.get_secret_value(), httponly=True, path=REFRESH_COOKIE_PATH,
        expires=tokens.refresh_expires_at, **common,  # type: ignore[arg-type]
    )
    response.set_cookie(
        CSRF_COOKIE, tokens.csrf_token, httponly=False, path="/",
        expires=tokens.refresh_expires_at, **common,  # type: ignore[arg-type]
    )


def clear_session_cookies(response: Response) -> None:
    """Instruct the browser to drop all three cookies."""
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
    response.delete_cookie(CSRF_COOKIE, path="/")


async def require_csrf(request: Request) -> None:
    """FastAPI dependency: reject a request whose CSRF header does not match its cookie.

    Raises:
        HTTPException: 403 when either is missing or they differ.
    """
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing or invalid CSRF token")
