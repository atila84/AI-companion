"""A small in-memory, per-client rate limiter for auth endpoints.

Credential stuffing is the obvious attack on a login/register surface, so these
routes get a limit before they get anything else.

**Single-process only.** State lives in this process's memory, so with N
workers the effective limit is N times higher and a restart clears it. Move to
a shared store (Redis) when running more than one worker. That is deliberately
not built yet (YAGNI): there is one process today.
"""

import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status


class RateLimiter:
    """Sliding-window limiter keyed by client address."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        """Initialize the limiter.

        Args:
            max_requests: Requests allowed per client within the window.
            window_seconds: Window length.

        Raises:
            ValueError: A bound is not positive.
        """
        if max_requests <= 0 or window_seconds <= 0:
            raise ValueError(
                f"max_requests and window_seconds must be positive "
                f"(got {max_requests}, {window_seconds})"
            )
        self._max = max_requests
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, now: float | None = None) -> float | None:
        """Record a request and decide whether it is allowed.

        Args:
            key: Client identifier.
            now: Current monotonic time; injectable for tests.

        Returns:
            `None` if allowed, otherwise seconds until the client may retry.
        """
        now = time.monotonic() if now is None else now
        hits = self._hits[key]
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        if len(hits) >= self._max:
            return hits[0] + self._window - now
        hits.append(now)
        return None

    async def __call__(self, request: Request) -> None:
        """FastAPI dependency: reject with 429 when the client is over the limit.

        Args:
            request: The incoming request.

        Raises:
            HTTPException: 429 with a `Retry-After` header.
        """
        client = request.client.host if request.client else "unknown"
        retry_after = self.check(client)
        if retry_after is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Try again later.",
                headers={"Retry-After": str(max(1, int(retry_after) + 1))},
            )
