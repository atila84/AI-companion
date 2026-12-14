"""FastAPI dependencies that hand repositories and a commit hook to the API layer.

They live here, not in `api/deps.py`, because they must name `AsyncSession` and
`api/` may not import SQLAlchemy (`tests/unit/test_layering.py`). FastAPI caches
`get_session` per request, so every dependency below shares one session and
therefore one transaction.
"""

from collections.abc import Awaitable, Callable
from functools import lru_cache

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings, split_keys
from src.db import get_session
from src.repositories.share_event_repository import ShareEventRepository
from src.repositories.encryption import ContentCipher, FernetCipher
from src.repositories.memory_repository import MemoryRepository, memory_scope
from src.repositories.message_repository import MessageRepository
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.age_verification_repository import AgeVerificationRepository
from src.repositories.crisis_event_repository import CrisisEventRepository
from src.repositories.email_verification_repository import EmailVerificationRepository
from src.repositories.password_reset_repository import PasswordResetRepository
from src.repositories.usage_repository import UsageRepository
from src.repositories.export_sources import ExportSources
from src.repositories.subscription_repository import SubscriptionRepository
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.summary_repository import SessionSummaryRepository
from src.repositories.session_repository import SessionRepository
from src.repositories.user_repository import UserRepository


async def get_user_repository(session: AsyncSession = Depends(get_session)) -> UserRepository:
    """Return a `UserRepository` bound to this request's session."""
    return UserRepository(session)


async def get_commit(session: AsyncSession = Depends(get_session)) -> Callable[[], Awaitable[None]]:
    """Return a callable that commits this request's transaction."""
    return session.commit


async def get_session_repository(session: AsyncSession = Depends(get_session)) -> SessionRepository:
    """Return a `SessionRepository` bound to this request's session."""
    return SessionRepository(session)


async def get_companion_repository(session: AsyncSession = Depends(get_session)) -> CompanionRepository:
    """Return a `CompanionRepository` bound to this request's session."""
    return CompanionRepository(session)


async def get_persona_repository(session: AsyncSession = Depends(get_session)) -> PersonaRepository:
    """Return a `PersonaRepository` bound to this request's session."""
    return PersonaRepository(session)


async def get_share_event_repository(session: AsyncSession = Depends(get_session)) -> ShareEventRepository:
    """Return a `ShareEventRepository` bound to this request's session (S5.4)."""
    return ShareEventRepository(session)


async def get_chat_session_repository(session: AsyncSession = Depends(get_session)) -> ChatSessionRepository:
    """Return a `ChatSessionRepository` bound to this request's session."""
    return ChatSessionRepository(session)


@lru_cache
def _cipher_for(keys: tuple[str, ...]) -> ContentCipher:
    """Build (once per distinct key set) the cipher for stored chat content."""
    return FernetCipher(list(keys))


async def get_message_repository(
    session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> MessageRepository:
    """Return a `MessageRepository` that encrypts with the configured keys."""
    return MessageRepository(session, _cipher_for(tuple(split_keys(settings.message_encryption_keys))))


async def get_memory_repository(
    session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> MemoryRepository:
    """Return a `MemoryRepository` that decrypts with the configured keys."""
    return MemoryRepository(session, _cipher_for(tuple(split_keys(settings.message_encryption_keys))))


async def get_summary_repository(
    session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> SessionSummaryRepository:
    """Return a `SessionSummaryRepository` that decrypts with the configured keys."""
    return SessionSummaryRepository(session, _cipher_for(tuple(split_keys(settings.message_encryption_keys))))


async def get_age_verification_repository(session: AsyncSession = Depends(get_session)) -> AgeVerificationRepository:
    """Return an `AgeVerificationRepository` bound to this request's session."""
    return AgeVerificationRepository(session)


async def get_usage_repository(session: AsyncSession = Depends(get_session)) -> UsageRepository:
    """Return a `UsageRepository` bound to this request's session (for reads; recording uses its own sessions)."""
    return UsageRepository(session)


async def get_subscription_repository(session: AsyncSession = Depends(get_session)) -> SubscriptionRepository:
    """Return a `SubscriptionRepository` bound to this request's session."""
    return SubscriptionRepository(session)


async def get_export_sources(
    session: AsyncSession = Depends(get_session),
    messages: MessageRepository = Depends(get_message_repository),
    memory: MemoryRepository = Depends(get_memory_repository),
    summaries: SessionSummaryRepository = Depends(get_summary_repository),
) -> ExportSources:
    """Return every repository the data export reads, all bound to this request's session."""
    return ExportSources(
        users=UserRepository(session), companions=CompanionRepository(session), personas=PersonaRepository(session),
        chats=ChatSessionRepository(session), messages=messages, memory=memory, summaries=summaries,
        age=AgeVerificationRepository(session), subscriptions=SubscriptionRepository(session),
        usage=UsageRepository(session), crisis=CrisisEventRepository(session),
    )


async def get_email_verification_repository(session: AsyncSession = Depends(get_session)) -> EmailVerificationRepository:
    """Return an `EmailVerificationRepository` bound to this request's session."""
    return EmailVerificationRepository(session)


async def get_password_reset_repository(session: AsyncSession = Depends(get_session)) -> PasswordResetRepository:
    """Return a `PasswordResetRepository` bound to this request's session."""
    return PasswordResetRepository(session)
