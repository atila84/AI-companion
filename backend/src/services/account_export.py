"""Building the data export (S6.1.2)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from src.models.export import (
    AccountExport,
    ExportedAccount,
    ExportedAgeCheck,
    ExportedChat,
    ExportedCompanion,
    ExportedCrisisEvent,
    ExportedFact,
    ExportedInvoice,
    ExportedMessage,
    ExportedPersona,
    ExportedSubscription,
    ExportedUsage,
)
from src.repositories.export_sources import ExportSources

#: Page size when walking a user's chats, and a ceiling on messages per chat in one export.
CHAT_PAGE = 200
MESSAGES_PER_CHAT = 100_000
_EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)


class AccountExportService:
    """Gathers one user's data. Every query is scoped by that user's id, so nothing of anyone else's can appear."""

    def __init__(self, sources: ExportSources) -> None:
        """Initialize the service.

        Args:
            sources: The repositories to read from.
        """
        self._s = sources

    async def _chats(self, user_id: UUID) -> list[ExportedChat]:
        out: list[ExportedChat] = []
        offset = 0
        while True:
            page = await self._s.chats.list_for_user(user_id, limit=CHAT_PAGE, offset=offset)
            for chat in page:
                messages = await self._s.messages.list_recent(chat.id, limit=MESSAGES_PER_CHAT)
                summary = await self._s.summaries.get(chat.id)
                out.append(
                    ExportedChat(
                        title=chat.title,
                        created_at=chat.created_at,
                        summary=(summary.summary or None) if summary else None,
                        messages=[
                            ExportedMessage(
                                role=m.role, content=m.content, media_type=m.media_type, media_url=m.media_url,
                                created_at=m.created_at,
                            )
                            for m in messages
                        ],
                    )
                )
            if len(page) < CHAT_PAGE:
                return out
            offset += CHAT_PAGE

    async def _facts(self, companion_id: UUID) -> list[ExportedFact]:
        facts = await self._s.memory.list_all(companion_id)
        sources = await self._s.memory.source_sessions([f.source_message_id for f in facts if f.source_message_id])
        return [
            ExportedFact(
                category=f.category, key=f.key, value=f.value, pinned=f.pinned, edited_by_you=f.user_edited,
                replaced=f.superseded_by is not None,
                learned_in_chat=sources[f.source_message_id].title if f.source_message_id in sources else None,
                created_at=f.created_at,
            )
            for f in facts
        ]

    async def build(self, user_id: UUID) -> AccountExport:
        """Collect everything stored about `user_id`."""
        s = self._s
        user = await s.users.get(user_id)
        if user is None:
            raise LookupError(f"No user {user_id}")
        companions = await s.companions.list_for_user(user_id)
        exported_companions: list[ExportedCompanion] = []
        facts: list[ExportedFact] = []
        for c in companions:
            persona = await s.personas.get(c.persona_id)
            exported_companions.append(
                ExportedCompanion(
                    name=c.name, mode=c.mode, persona_name=persona.name if persona else "",
                    memory_enabled=c.memory_enabled, created_at=c.created_at,
                )
            )
            facts += await self._facts(c.id)

        usage = await s.usage.cost_by_user(_EPOCH, datetime.now(timezone.utc) + timedelta(days=1), user_id=user_id)
        return AccountExport(
            exported_at=datetime.now(timezone.utc),
            account=ExportedAccount(
                email=user.email, created_at=user.created_at, tier=user.tier,
                signs_in_with_google=user.google_sub is not None, has_password=user.password_hash is not None,
            ),
            companions=exported_companions,
            personas=[
                ExportedPersona(
                    name=p.name, backstory=p.backstory, personality=p.personality, tone=p.tone, system_text=p.system_text,
                    default_mode=p.default_mode, created_at=p.created_at,
                )
                for p in await s.personas.list_for_user(user_id)
            ],
            chats=await self._chats(user_id),
            memory=facts,
            age_checks=[ExportedAgeCheck(status=a.status.value, created_at=a.created_at) for a in await s.age.list_for_user(user_id)],
            subscriptions=[
                ExportedSubscription(
                    plan=x.plan, status=x.status.value, renews_or_ends_at=x.current_period_end,
                    cancelled=x.cancel_at_period_end, created_at=x.created_at,
                )
                for x in await s.subscriptions.list_all_for_user(user_id)
            ],
            invoices=[
                ExportedInvoice(
                    plan=i.plan, amount_cents=i.amount_cents, currency=i.currency, descriptor=i.descriptor,
                    status=i.status, created_at=i.created_at,
                )
                for i in await s.subscriptions.list_invoices(user_id, limit=10_000)
            ],
            usage=[
                ExportedUsage(kind=u.kind, events=u.events, input_tokens=u.input_tokens, output_tokens=u.output_tokens, units=u.units)
                for u in usage
            ],
            crisis_referrals=[
                ExportedCrisisEvent(occurred_at=e.occurred_at, source=e.source, level=e.level, category=e.category)
                for e in await s.crisis.list_for_user(user_id)
            ],
        )
