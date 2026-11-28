"""Google OAuth 2.0 (authorization code + PKCE) behind a small seam.

`AuthService` only ever sees a `GoogleIdentity`; how it was obtained is this
module's business, so tests substitute a fake and never reach Google.

Identity comes from Google's `userinfo` endpoint, called with the access token
we just received over TLS from the token endpoint. That avoids hand-rolling
JWT/JWKS signature verification: we trust Google's own response, not a token
a client handed us.
"""

import base64
import hashlib
from typing import Protocol
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field, SecretStr

AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"

#: Seconds to wait on Google before giving up; a hung sign-in is worse than a failed one.
REQUEST_TIMEOUT_SECONDS = 10.0


class GoogleAuthError(Exception):
    """Raised when Google rejects the exchange or returns something unusable."""


class GoogleIdentity(BaseModel):
    """Who Google says the user is."""

    sub: str = Field(min_length=1, description="Google's stable, unique account id.")
    email: str = Field(min_length=3, description="The account's email address.")
    email_verified: bool = Field(description="Whether Google has verified ownership of `email`.")


class GoogleOAuthClient(Protocol):
    """What `AuthService` and the routes need from Google."""

    def authorization_url(self, state: str, code_challenge: str) -> str:
        """Return the URL to send the browser to."""
        ...

    async def fetch_identity(self, code: str, code_verifier: str) -> GoogleIdentity:
        """Exchange an authorization code for the user's identity."""
        ...


def pkce_challenge(code_verifier: str) -> str:
    """Derive the S256 PKCE challenge for a verifier (RFC 7636 §4.2).

    Args:
        code_verifier: The high-entropy secret kept in the user's cookie.

    Returns:
        `BASE64URL(SHA256(verifier))` without padding.
    """
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class HttpGoogleOAuthClient:
    """Talks to Google over HTTPS."""

    def __init__(
        self,
        client_id: str,
        client_secret: SecretStr,
        redirect_uri: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize the client.

        Args:
            client_id: OAuth client id from Google Cloud Console.
            client_secret: OAuth client secret.
            redirect_uri: Must exactly match one registered in the console.
            http_client: Injectable for tests; a fresh one is made per call otherwise.
        """
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http_client = http_client

    def authorization_url(self, state: str, code_challenge: str) -> str:
        """Build the Google consent-screen URL.

        Args:
            state: CSRF token to be echoed back to the callback.
            code_challenge: PKCE S256 challenge.

        Returns:
            The URL to redirect the browser to.
        """
        query = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self._redirect_uri,
                "response_type": "code",
                "scope": "openid email",
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{AUTHORIZATION_ENDPOINT}?{query}"

    async def fetch_identity(self, code: str, code_verifier: str) -> GoogleIdentity:
        """Exchange the authorization code, then read the user's identity.

        Args:
            code: Authorization code from the callback.
            code_verifier: PKCE verifier matching the challenge sent earlier.

        Returns:
            The verified identity claims.

        Raises:
            GoogleAuthError: Either request failed, or the response lacked the
                fields we require.
        """
        if self._http_client is not None:
            return await self._fetch(self._http_client, code, code_verifier)
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            return await self._fetch(client, code, code_verifier)

    async def _fetch(self, client: httpx.AsyncClient, code: str, code_verifier: str) -> GoogleIdentity:
        try:
            token_response = await client.post(
                TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret.get_secret_value(),
                    "redirect_uri": self._redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                },
            )
            token_response.raise_for_status()
            access_token = token_response.json()["access_token"]

            info_response = await client.get(
                USERINFO_ENDPOINT, headers={"Authorization": f"Bearer {access_token}"}
            )
            info_response.raise_for_status()
            claims = info_response.json()
            return GoogleIdentity(
                sub=claims["sub"],
                email=claims["email"],
                email_verified=claims.get("email_verified") is True,
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            # Deliberately not echoing Google's body: it can contain the code.
            raise GoogleAuthError(f"Google sign-in failed: {type(exc).__name__}") from exc
