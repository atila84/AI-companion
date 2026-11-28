"""FastAPI dependency wiring.

Centralizing construction here (rather than instantiating services inline in
route handlers) is also what makes `test_chat_endpoint.py` able to swap in a
fake `ProviderResolver` via `app.dependency_overrides[get_provider_resolver]`
without touching the route or service code.
"""

from collections.abc import Awaitable, Callable
from functools import lru_cache

from fastapi import Depends, Request

from src.api.rate_limit import RateLimiter
from src.config import Settings, get_settings
from src.repositories.session_deps import get_commit, get_user_repository
from src.repositories.user_repository import UserRepository
from src.services.auth_service import AuthService
from src.services.password_hasher import Argon2PasswordHasher, PasswordHasher
from src.services.chat_service import ChatService
from src.services.image_router import ImageProviderResolver
from src.services.provider_router import ProviderResolver
from src.services.safety.image_content_guard import ImageContentGuard
from src.services.safety.uncensored_guard import UncensoredSafetyGuard
from src.services.safety.video_content_guard import VideoContentGuard
from src.services.video_router import VideoProviderResolver


def get_provider_resolver(settings: Settings = Depends(get_settings)) -> ProviderResolver:
    """Return a `ProviderResolver` wired to the active settings/catalog."""
    return ProviderResolver(settings)


def get_safety_guard() -> UncensoredSafetyGuard:
    """Return the `UncensoredSafetyGuard` applied to uncensored providers."""
    return UncensoredSafetyGuard()


def get_image_resolver(settings: Settings = Depends(get_settings)) -> ImageProviderResolver:
    """Return an `ImageProviderResolver` wired to the active settings/catalog."""
    return ImageProviderResolver(settings)


def get_image_content_guard() -> ImageContentGuard:
    """Return the `ImageContentGuard` applied to every image prompt."""
    return ImageContentGuard()


def get_video_resolver(settings: Settings = Depends(get_settings)) -> VideoProviderResolver:
    """Return a `VideoProviderResolver` wired to the active settings/catalog."""
    return VideoProviderResolver(settings)


def get_video_content_guard() -> VideoContentGuard:
    """Return the `VideoContentGuard` applied to every video prompt."""
    return VideoContentGuard()


def get_chat_service(
    resolver: ProviderResolver = Depends(get_provider_resolver),
    safety_guard: UncensoredSafetyGuard = Depends(get_safety_guard),
    image_resolver: ImageProviderResolver = Depends(get_image_resolver),
    image_content_guard: ImageContentGuard = Depends(get_image_content_guard),
    video_resolver: VideoProviderResolver = Depends(get_video_resolver),
    video_content_guard: VideoContentGuard = Depends(get_video_content_guard),
) -> ChatService:
    """Return a `ChatService` wired to provider resolution and the safety guards."""
    return ChatService(
        resolver, safety_guard, image_resolver, image_content_guard, video_resolver, video_content_guard
    )


@lru_cache
def _auth_rate_limiter(max_requests: int, window_seconds: int) -> RateLimiter:
    """Return the process-wide limiter for these bounds (state must persist across requests)."""
    return RateLimiter(max_requests, window_seconds)


async def get_auth_rate_limiter(request: Request, settings: Settings = Depends(get_settings)) -> None:
    """Apply the auth-endpoint rate limit, raising 429 when exceeded."""
    await _auth_rate_limiter(settings.auth_rate_limit_max_requests, settings.auth_rate_limit_window_seconds)(request)


@lru_cache
def get_password_hasher() -> PasswordHasher:
    """Return the process-wide password hasher."""
    return Argon2PasswordHasher()


def get_auth_service(
    users: UserRepository = Depends(get_user_repository),
    hasher: PasswordHasher = Depends(get_password_hasher),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> AuthService:
    """Return an `AuthService` wired to this request's session."""
    return AuthService(users, hasher, commit)
