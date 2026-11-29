"""Security headers and a request-size limit (S6.4.1), as plain ASGI middleware."""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: Largest request body accepted. Chat messages are capped far below this; it stops a huge upload being read at all.
MAX_BODY_BYTES = 1_000_000

_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    # This is an API: it never needs to load or run anything, so say so.
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
]


class SecurityHeadersMiddleware:
    """Adds hardening headers to every response, HSTS too when serving production over HTTPS, and `no-store` to
    anything under `/api/` so no proxy or browser cache keeps personal data."""

    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        """Wrap `app`. `hsts` is true in production."""
        self.app, self._hsts = app, hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api = scope["path"].startswith("/api/")

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {k.lower() for k, _ in headers}
                headers.extend(h for h in _HEADERS if h[0] not in present)
                if self._hsts:
                    headers.append((b"strict-transport-security", b"max-age=63072000; includeSubDomains"))
                if api and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
            await send(message)

        await self.app(scope, receive, wrapped)


class BodyLimitMiddleware:
    """Rejects a request whose declared body is over `MAX_BODY_BYTES` with 413, before it is read."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap `app`."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            for name, value in scope["headers"]:
                if name == b"content-length" and value.isdigit() and int(value) > MAX_BODY_BYTES:
                    await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json")]})
                    await send({"type": "http.response.body", "body": b'{"detail":"request_too_large"}'})
                    return
        await self.app(scope, receive, send)
