"""The repositories the data export reads, bundled (S6.1.2). Lives here so `repositories/session_deps.py` can build it."""

from dataclasses import dataclass

from src.repositories.age_verification_repository import AgeVerificationRepository
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.crisis_event_repository import CrisisEventRepository
from src.repositories.memory_repository import MemoryRepository
from src.repositories.message_repository import MessageRepository
from src.repositories.subscription_repository import SubscriptionRepository
from src.repositories.summary_repository import SessionSummaryRepository
from src.repositories.usage_repository import UsageRepository
from src.repositories.user_repository import UserRepository


@dataclass(frozen=True)
class ExportSources:
    """Everything the export reads: one repository per kind of data."""

    users: UserRepository
    companions: CompanionRepository
    personas: PersonaRepository
    chats: ChatSessionRepository
    messages: MessageRepository
    memory: MemoryRepository
    summaries: SessionSummaryRepository
    age: AgeVerificationRepository
    subscriptions: SubscriptionRepository
    usage: UsageRepository
    crisis: CrisisEventRepository
