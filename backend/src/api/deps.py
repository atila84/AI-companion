"""FastAPI dependency wiring.

Centralizing construction here (rather than instantiating services inline in
route handlers) is also what makes `test_chat_endpoint.py` able to swap in a
fake `ProviderResolver` via `app.dependency_overrides[get_provider_resolver]`
without touching the route or service code.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from uuid import UUID

from fastapi import Depends, HTTPException, Request, status

from src.api.rate_limit import RateLimiter
from src.config import Settings, get_settings
from src.api.cookies import ACCESS_COOKIE
from src.models.chat import ChatRequest
from src.models.auth import UserPublic
from src.personas.base import PersonaConfig
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.memory_repository import MemoryRepository, memory_scope
from src.repositories.summary_repository import SessionSummaryRepository, summary_scope
from src.repositories.message_repository import MessageRepository
from src.repositories.session_deps import _cipher_for
from src.config import split_keys
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.session_deps import (
    get_email_verification_repository,
    get_age_verification_repository,
    get_email_verification_repository,
    get_password_reset_repository,
    get_export_sources,
    get_subscription_repository,
    get_usage_repository,
    get_chat_session_repository,
    get_commit,
    get_companion_repository,
    get_memory_repository,
    get_message_repository,
    get_persona_repository,
    get_session_repository,
    get_share_event_repository,
    get_summary_repository,
    get_user_repository,
)
from src.repositories.session_repository import SessionRepository
from src.repositories.share_event_repository import ShareEventRepository
from src.repositories.user_repository import UserRepository
from src.repositories.age_verification_repository import AgeVerificationRepository
from src.repositories.crisis_event_repository import crisis_scope
from src.repositories.subscription_repository import SubscriptionRepository
from src.repositories.export_sources import ExportSources
from src.repositories.email_verification_repository import EmailVerificationRepository
from src.repositories.password_reset_repository import PasswordResetRepository
from src.services.account_export import AccountExportService
from src.services.account_service import AccountService
from src.services.email_verification_service import EmailVerificationService
from src.services.password_service import PasswordService
from src.services.billing.entitlements import Entitlements
from src.services.email.mailer import Mailer, shared_mailer
from src.services.billing.providers import build_billing_provider
from src.services.billing.service import BillingService
from src.services.usage.free_tier import FreeTierPolicy
from src.services.picture_check import PictureCheck, YuNetFaceCounter
from src.services.usage.fair_use import FairUseService
from src.repositories.usage_repository import UsageRepository, usage_scope
from src.services.usage.meter import DbUsageLog, UsageMeter
from src.services.usage.pricing import UsagePricing
from src.services.age_verification.base import AgeVerificationProvider
from src.services.age_verification.providers import build_age_provider
from src.services.age_verification.service import AgeVerificationService
from src.services.safety.crisis_log import CrisisEventLog, DbCrisisEventLog
from src.services.auth_service import AuthService
from src.services.chat_session_service import ChatSessionNotFoundError, ChatSessionService
from src.services.companion_service import CompanionService, PersonaNotFoundError
from src.services.conversation_service import ConversationService
from src.services.memory_extraction import MemoryExtractor
from src.services.memory_service import MemoryService
from src.services.persona_service import PersonaService
from src.services.session_summary import SessionSummarizer
from src.services.google_identity import GoogleOAuthClient, HttpGoogleOAuthClient
from src.services.password_hasher import Argon2PasswordHasher, PasswordHasher
from src.services.session_service import InvalidSessionError, SessionService
from src.services.chat_service import ChatService
from src.services.image_router import ImageProviderResolver
from src.services.provider_router import ProviderResolver
from src.services.media_intent import MediaIntentReader
from src.services.safety.image_content_guard import ImageContentGuard
from src.services.safety.output_checker import UncheckedLocalImages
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


def get_image_content_guard(settings: Settings = Depends(get_settings)) -> ImageContentGuard:
    """Return the `ImageContentGuard` applied to every image prompt.

    With no checker sexual images are refused; `ALLOW_UNCHECKED_EXPLICIT_IMAGES` (development only) lets local ones through.
    """
    return ImageContentGuard(UncheckedLocalImages() if settings.allow_unchecked_explicit_images else None)


def get_video_resolver(settings: Settings = Depends(get_settings)) -> VideoProviderResolver:
    """Return a `VideoProviderResolver` wired to the active settings/catalog."""
    return VideoProviderResolver(settings)


def get_video_content_guard() -> VideoContentGuard:
    """Return the `VideoContentGuard` applied to every video prompt."""
    return VideoContentGuard()


def get_billing_service(
    subscriptions: SubscriptionRepository = Depends(get_subscription_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    settings: Settings = Depends(get_settings),
) -> BillingService:
    """Return a `BillingService` wired to this request's session and the configured payment provider."""
    return BillingService(subscriptions, build_billing_provider(settings), settings, commit, get_mailer(settings))


def get_mailer(settings: Settings = Depends(get_settings)) -> Mailer:
    """Return the mailer (the console one in development: nothing is delivered)."""
    return shared_mailer(settings)


def get_entitlements(settings: Settings = Depends(get_settings)) -> Entitlements:
    """Return the tier-feature gate (a no-op until a billing provider is configured)."""
    return Entitlements(settings)


@lru_cache
def _pricing_for(catalog_signature: str) -> UsagePricing:
    """Build (once) the price lookup for the configured catalogs."""
    return UsagePricing(get_settings())


def get_usage_meter(settings: Settings = Depends(get_settings)) -> UsageMeter:
    """Return the meter that records what each generation costs; it uses its own database sessions."""
    return UsageMeter(_pricing_for(repr([e.id for e in settings.model_catalog])), DbUsageLog(usage_scope()))


def get_fair_use_service(
    usage: UsageRepository = Depends(get_usage_repository),
    settings: Settings = Depends(get_settings),
) -> FairUseService:
    """Return the fair-use limiter, reading this request's usage in one query."""
    return FairUseService(usage, settings)


def get_free_tier_policy(
    usage: UsageRepository = Depends(get_usage_repository),
    settings: Settings = Depends(get_settings),
) -> FreeTierPolicy:
    """Return what bounds free use: its model and its shared daily budget."""
    return FreeTierPolicy(usage, settings)


@lru_cache
def _share_report_limiter() -> RateLimiter:
    """Return the process-wide limiter for reports of shared characters: 10 an hour per address (S5.4)."""
    return RateLimiter(10, 3600)


async def limit_share_reports(request: Request) -> None:
    """Bound how many reports one address can send, so a visitor cannot suspend a character alone."""
    await _share_report_limiter()(request)


@lru_cache
def _anonymous_chat_limiter(max_requests: int, window_seconds: int) -> RateLimiter:
    """Return the process-wide limiter for anonymous chat (state must persist across requests)."""
    return RateLimiter(max_requests, window_seconds)


async def get_anonymous_chat_limiter(request: Request, settings: Settings = Depends(get_settings)) -> RateLimiter:
    """Return the anonymous-chat limiter; the route applies it only to visitors who are not signed in."""
    return _anonymous_chat_limiter(settings.anonymous_chat_max_requests, settings.anonymous_chat_window_seconds)


def get_crisis_event_log() -> CrisisEventLog:
    """Return the recorder for crisis interventions (SB 243 reporting); it uses its own database sessions."""
    return DbCrisisEventLog(crisis_scope())


def get_chat_service(
    resolver: ProviderResolver = Depends(get_provider_resolver),
    safety_guard: UncensoredSafetyGuard = Depends(get_safety_guard),
    image_resolver: ImageProviderResolver = Depends(get_image_resolver),
    image_content_guard: ImageContentGuard = Depends(get_image_content_guard),
    video_resolver: VideoProviderResolver = Depends(get_video_resolver),
    video_content_guard: VideoContentGuard = Depends(get_video_content_guard),
    crisis_log: CrisisEventLog = Depends(get_crisis_event_log),
    usage: UsageMeter = Depends(get_usage_meter),
    settings: Settings = Depends(get_settings),
) -> ChatService:
    """Return a `ChatService` wired to provider resolution, the safety guards, the crisis-event log, the meter and,
    unless `MEDIA_INTENT_ENABLED=false`, the model that reads picture and video requests (S8.4)."""
    return ChatService(
        resolver,
        safety_guard,
        image_resolver,
        image_content_guard,
        video_resolver,
        video_content_guard,
        crisis_log=crisis_log,
        usage=usage,
        media_intent=MediaIntentReader(usage) if settings.media_intent_enabled else None,
        picture_check=get_picture_check(settings.face_detector_model, settings.face_detector_min_score,
                                        settings.face_recognizer_model, settings.same_person_threshold)
        if settings.picture_check_enabled else None,
    )


@lru_cache
def get_picture_check(model_path: Path, min_score: float, recognizer_path: Path, threshold: float) -> PictureCheck:
    """Return the process-wide picture check (S8.11, S8.20). Raises at the first request if a face model is missing."""
    return PictureCheck(YuNetFaceCounter(model_path, min_score, recognizer_path, threshold))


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


def get_google_client(settings: Settings = Depends(get_settings)) -> GoogleOAuthClient:
    """Return the Google OAuth client, or 503 if Google sign-in is not configured."""
    if not settings.google_client_id or settings.google_client_secret is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Google sign-in is not configured (set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)",
        )
    return HttpGoogleOAuthClient(
        settings.google_client_id, settings.google_client_secret, settings.google_redirect_uri
    )


def get_session_service(
    sessions: SessionRepository = Depends(get_session_repository),
    users: UserRepository = Depends(get_user_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    settings: Settings = Depends(get_settings),
) -> SessionService:
    """Return a `SessionService` wired to this request's session and the TTL settings."""
    return SessionService(
        sessions,
        users,
        commit,
        access_ttl=timedelta(minutes=settings.access_token_ttl_minutes),
        refresh_ttl=timedelta(days=settings.refresh_token_ttl_days),
    )


async def get_current_user(
    request: Request, sessions: SessionService = Depends(get_session_service)
) -> UserPublic:
    """Return the signed-in user, or raise 401.

    Use as a dependency on any route that requires authentication.
    """
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        return await sessions.authenticate(token)
    except InvalidSessionError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired") from None


@lru_cache
def _age_provider_for(provider_name: str) -> AgeVerificationProvider:
    """Build (once per configured name) the age-verification provider."""
    return build_age_provider(get_settings())


def get_age_verification_service(
    records: AgeVerificationRepository = Depends(get_age_verification_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    settings: Settings = Depends(get_settings),
) -> AgeVerificationService:
    """Return an `AgeVerificationService` wired to this request's session and the configured provider."""
    return AgeVerificationService(records, _age_provider_for(settings.age_verification_provider), commit)


def get_companion_service(
    companions: CompanionRepository = Depends(get_companion_repository),
    personas: PersonaRepository = Depends(get_persona_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    age: AgeVerificationService = Depends(get_age_verification_service),
) -> CompanionService:
    """Return a `CompanionService` wired to this request's session."""
    return CompanionService(companions, personas, commit, intimate_gate=age.is_verified)


async def get_optional_user(
    request: Request, sessions: SessionService = Depends(get_session_service)
) -> UserPublic | None:
    """Return the signed-in user, or `None` for an anonymous or expired session.

    For routes that work signed-out but personalize when signed in. Never raises.
    """
    token = request.cookies.get(ACCESS_COOKIE)
    if not token:
        return None
    try:
        return await sessions.authenticate(token)
    except InvalidSessionError:
        return None


class ChatPersonaResolver:
    """Decides which persona and mode a chat turn runs under (S7.2).

    **A saved chat is played by the companion it belongs to**, the same one its memory comes from. Resolving
    it from anywhere else (the user's first companion, say) would let an intimate chat and a companionship
    chat swap modes, and the 18+ gate would then check the wrong one.
    """

    def __init__(
        self, companions: CompanionService, sessions: ChatSessionRepository, age: AgeVerificationService
    ) -> None:
        """Initialize the resolver.

        Args:
            companions: Turns a companion into a persona.
            sessions: Finds a chat's companion, owner-scoped.
            age: Answers whether the user is a verified adult.
        """
        self._companions = companions
        self._sessions = sessions
        self._age = age

    async def resolve(
        self,
        user: UserPublic | None,
        session_id: UUID | None,
        persona_slug: str | None = None,
        share_token: str | None = None,
    ) -> PersonaConfig:
        """Return the persona for this turn.

        Anonymous requests get the default persona. A companion left in `intimate` mode by a user who is
        **not** a verified adult (verification revoked, a provider change) is played in `companionship`
        instead: the stored mode is untouched, but the 18+ tier is never reachable without a verified record.

        Args:
            user: The signed-in user, if any.
            session_id: The saved chat, or `None` for a stateless one (played by the oldest companion).
            persona_slug: A starter being tried in a stateless chat.
            share_token: A shared character being tried in a stateless chat (S5.5).

        Raises:
            ChatSessionNotFoundError: The chat does not exist or is not the user's.
            PersonaNotFoundError: No starter has that slug.
        """
        if session_id is None and persona_slug is not None:
            return await self._companions.starter_persona(persona_slug)
        if session_id is None and share_token is not None:
            return await self._companions.shared_persona(share_token)
        if user is None:
            return PersonaConfig()
        companion_id: UUID | None = None
        if session_id is not None:
            session = await self._sessions.get_for_user(session_id, user.id)
            if session is None:
                raise ChatSessionNotFoundError(str(session_id))
            companion_id = session.companion_id
        persona = await self._companions.chat_persona(user.id, companion_id)
        if persona.mode == "intimate" and not await self._age.is_verified(user.id):
            return persona.model_copy(update={"mode": "companionship"})
        return persona


def get_chat_persona_resolver(
    companions: CompanionService = Depends(get_companion_service),
    sessions: ChatSessionRepository = Depends(get_chat_session_repository),
    age: AgeVerificationService = Depends(get_age_verification_service),
) -> ChatPersonaResolver:
    """Return a `ChatPersonaResolver` wired to this request's session."""
    return ChatPersonaResolver(companions, sessions, age)


async def get_chat_persona(
    request: ChatRequest,
    user: UserPublic | None = Depends(get_optional_user),
    resolver: ChatPersonaResolver = Depends(get_chat_persona_resolver),
) -> PersonaConfig:
    """Return the persona for a chat request, from the chat named in its body. 404 if it is not the user's."""
    try:
        return await resolver.resolve(user, request.session_id, request.persona_slug, request.share_token)
    except PersonaNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Character not found") from None
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None


async def get_session_persona(
    session_id: UUID,
    user: UserPublic | None = Depends(get_optional_user),
    resolver: ChatPersonaResolver = Depends(get_chat_persona_resolver),
) -> PersonaConfig:
    """Return the persona for a route with a `{session_id}` path. 404 if it is not the user's."""
    try:
        return await resolver.resolve(user, session_id)
    except ChatSessionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found") from None


def get_chat_session_service(
    sessions: ChatSessionRepository = Depends(get_chat_session_repository),
    companions: CompanionService = Depends(get_companion_service),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> ChatSessionService:
    """Return a `ChatSessionService` wired to this request's session."""
    return ChatSessionService(sessions, companions, commit)


def get_memory_extractor(
    resolver: ProviderResolver = Depends(get_provider_resolver),
    settings: Settings = Depends(get_settings),
    usage: UsageMeter = Depends(get_usage_meter),
) -> MemoryExtractor | None:
    """Return the fact extractor, or `None` when memory extraction is switched off.

    It gets its own database sessions (`memory_scope`): it runs after the
    request, when the request's session may already be closed.
    """
    if not settings.memory_extraction_enabled:
        return None
    cipher = _cipher_for(tuple(split_keys(settings.message_encryption_keys)))
    return MemoryExtractor(
        resolver,
        memory_scope(cipher),
        model_id=settings.memory_extraction_model_id,
        timeout_seconds=settings.memory_extraction_timeout_seconds,
        usage=usage,
    )


def get_persona_service(
    personas: PersonaRepository = Depends(get_persona_repository),
    companions: CompanionRepository = Depends(get_companion_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    events: ShareEventRepository = Depends(get_share_event_repository),
) -> PersonaService:
    """Return a `PersonaService` wired to this request's session."""
    return PersonaService(personas, companions, commit, events)


def get_memory_service(
    companions: CompanionService = Depends(get_companion_service),
    facts: MemoryRepository = Depends(get_memory_repository),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    summaries: SessionSummaryRepository = Depends(get_summary_repository),
) -> MemoryService:
    """Return a `MemoryService` wired to this request's session."""
    return MemoryService(companions, facts, commit, summaries)


def get_session_summarizer(
    resolver: ProviderResolver = Depends(get_provider_resolver),
    settings: Settings = Depends(get_settings),
    usage: UsageMeter = Depends(get_usage_meter),
) -> SessionSummarizer | None:
    """Return the session summarizer, or `None` when summaries are switched off.

    Like the extractor it gets its own database sessions: it runs after the request.
    """
    if not settings.session_summary_enabled:
        return None
    cipher = _cipher_for(tuple(split_keys(settings.message_encryption_keys)))
    return SessionSummarizer(
        resolver,
        summary_scope(cipher),
        history_limit=settings.chat_history_limit,
        batch=settings.session_summary_batch,
        model_id=settings.session_summary_model_id,
        timeout_seconds=settings.memory_extraction_timeout_seconds,
        usage=usage,
    )


def get_conversation_service(
    sessions: ChatSessionRepository = Depends(get_chat_session_repository),
    messages: MessageRepository = Depends(get_message_repository),
    chat: ChatService = Depends(get_chat_service),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
    settings: Settings = Depends(get_settings),
    memory: MemoryExtractor | None = Depends(get_memory_extractor),
    facts: MemoryRepository = Depends(get_memory_repository),
    summaries: SessionSummaryRepository = Depends(get_summary_repository),
    summarizer: SessionSummarizer | None = Depends(get_session_summarizer),
) -> ConversationService:
    """Return a `ConversationService` wired to this request's session and history limit."""
    return ConversationService(
        sessions,
        messages,
        chat,
        commit,
        settings.chat_history_limit,
        memory,
        facts=facts,
        memory_budget_tokens=settings.memory_prompt_token_budget,
        summaries=summaries,
        summarizer=summarizer,
        recall_budget_tokens=settings.episodic_prompt_token_budget,
    )


def get_account_export_service(sources: ExportSources = Depends(get_export_sources)) -> AccountExportService:
    """Return the data-export builder."""
    return AccountExportService(sources)


def get_account_service(
    users: UserRepository = Depends(get_user_repository),
    hasher: PasswordHasher = Depends(get_password_hasher),
    billing: BillingService = Depends(get_billing_service),
    export: AccountExportService = Depends(get_account_export_service),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> AccountService:
    """Return an `AccountService` wired to this request's session."""
    return AccountService(users, hasher, billing, export, commit)


def get_password_service(
    users: UserRepository = Depends(get_user_repository),
    resets: PasswordResetRepository = Depends(get_password_reset_repository),
    sessions: SessionRepository = Depends(get_session_repository),
    hasher: PasswordHasher = Depends(get_password_hasher),
    mailer: Mailer = Depends(get_mailer),
    settings: Settings = Depends(get_settings),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> PasswordService:
    """Return a `PasswordService` wired to this request's session."""
    return PasswordService(users, resets, sessions, hasher, mailer, settings, commit)


def get_email_verification_service(
    users: UserRepository = Depends(get_user_repository),
    links: EmailVerificationRepository = Depends(get_email_verification_repository),
    mailer: Mailer = Depends(get_mailer),
    settings: Settings = Depends(get_settings),
    commit: Callable[[], Awaitable[None]] = Depends(get_commit),
) -> EmailVerificationService:
    """Return an `EmailVerificationService` wired to this request's session."""
    return EmailVerificationService(users, links, mailer, settings, commit)
