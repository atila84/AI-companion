"""Unit tests for the Google OAuth client, with Google replaced by `httpx.MockTransport`."""

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import SecretStr

from src.services.google_identity import GoogleAuthError, HttpGoogleOAuthClient

REDIRECT = "http://localhost:8000/api/auth/google/callback"


def _client(handler: httpx.MockTransport | None = None) -> HttpGoogleOAuthClient:
    http = httpx.AsyncClient(transport=handler) if handler else None
    return HttpGoogleOAuthClient("client-id", SecretStr("client-secret"), REDIRECT, http_client=http)


def test_authorization_url_carries_state_pkce_and_scope() -> None:
    url = _client().authorization_url(state="st", code_challenge="ch")

    parsed = urlparse(url)
    query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    assert parsed.netloc == "accounts.google.com"
    assert query["state"] == "st"
    assert query["code_challenge"] == "ch" and query["code_challenge_method"] == "S256"
    assert query["client_id"] == "client-id" and query["redirect_uri"] == REDIRECT
    assert query["response_type"] == "code" and "email" in query["scope"]


async def test_fetch_identity_exchanges_code_then_reads_userinfo() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1"})
        return httpx.Response(200, json={"sub": "g-1", "email": "a@x.com", "email_verified": True})

    identity = await _client(httpx.MockTransport(handler)).fetch_identity("the-code", "the-verifier")

    assert (identity.sub, identity.email, identity.email_verified) == ("g-1", "a@x.com", True)
    form = parse_qs(seen[0].content.decode())
    assert form["code"] == ["the-code"] and form["code_verifier"] == ["the-verifier"]
    assert form["grant_type"] == ["authorization_code"]
    assert seen[1].headers["Authorization"] == "Bearer at-1"


@pytest.mark.parametrize("verified", [None, "true", False])
async def test_only_a_literal_true_counts_as_verified(verified: object) -> None:
    """A string "true" or a missing claim must not pass as verification."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at"})
        claims: dict[str, object] = {"sub": "g", "email": "a@x.com"}
        if verified is not None:
            claims["email_verified"] = verified
        return httpx.Response(200, json=claims)

    identity = await _client(httpx.MockTransport(handler)).fetch_identity("c", "v")

    assert identity.email_verified is False


@pytest.mark.parametrize(
    "token_response",
    [
        httpx.Response(400, json={"error": "invalid_grant"}),
        httpx.Response(200, json={"no_token": True}),
        httpx.Response(200, text="not json"),
    ],
)
async def test_token_failures_raise_google_auth_error(token_response: httpx.Response) -> None:
    client = _client(httpx.MockTransport(lambda request: token_response))

    with pytest.raises(GoogleAuthError):
        await client.fetch_identity("c", "v")


async def test_userinfo_failure_raises_and_does_not_leak_the_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "secret-token"})
        return httpx.Response(401, text="secret-token rejected")

    with pytest.raises(GoogleAuthError) as exc_info:
        await _client(httpx.MockTransport(handler)).fetch_identity("c", "v")

    assert "secret-token" not in str(exc_info.value)
