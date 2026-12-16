"""ORM rows. Private to `repositories/` — nothing else may import this module.

Every row class must be imported by `migrations/env.py` to be visible to
Alembic autogenerate; importing this module is enough.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db import Base


class UserRow(Base):
    """The `users` table (product.md §6)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Stored lowercased by the service; the unique constraint is therefore
    # case-insensitive in practice.
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    # Nullable: accounts created through Google sign-in (S1.2.2) have no password.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, server_default="free")
    # When the person proved they own the address (a link emailed to it, or Google having verified it).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which version of the Terms and Privacy Policy the user accepted, and when (S6.5.1).
    terms_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SessionRow(Base):
    """The `auth_sessions` table: one row per signed-in browser."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # SHA-256 hex of high-entropy random tokens, so a database leak does not
    # hand out working sessions.
    access_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    previous_refresh_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    refresh_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PersonaRow(Base):
    """The `personas` table. Rows with a NULL `user_id` are starters seeded by migration."""

    __tablename__ = "personas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    slug: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    backstory: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    personality: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    tone: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    system_text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    default_mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default="companionship")
    # How the character is presented (S7.3). Only starters have these for now; none of it reaches the system prompt.
    tagline: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    vibe: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    greeting: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    avatar_key: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    appearance: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    age: Mapped[int | None] = mapped_column(nullable=True)
    # S5.2: the link a custom persona is shared under; NULL = not shared. Random, so it cannot be guessed or listed.
    share_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # S5.4: set when reports suspend sharing (link dead, re-sharing refused) until an operator reviews it.
    share_suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # S5.4: the last review; only reports after it count towards the threshold.
    share_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("share_token", name="uq_personas_share_token"),
        CheckConstraint("default_mode IN ('companionship','roleplay','intimate')", name="default_mode_valid"),
        CheckConstraint("age IS NULL OR age >= 21", name="age_adult"),
    )


class CompanionRow(Base):
    """The `companions` table. A user may have several (S7.2)."""

    __tablename__ = "companions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # RESTRICT: deleting a persona out from under a companion would silently
    # change who the user is talking to.
    persona_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personas.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default="companionship")
    # Set when the user wipes this companion's memory. Background work that started
    # before it must not write afterwards, and nothing older may be summarised again.
    # The user can pause memory: nothing is learned, summarised or injected while False.
    memory_enabled: Mapped[bool] = mapped_column(nullable=False, server_default="true")
    memory_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (CheckConstraint("mode IN ('companionship','roleplay','intimate')", name="mode_valid"),)


class ChatSessionRow(Base):
    """The `chat_sessions` table: one named conversation thread with a companion.

    Named `chat_sessions` (product.md §6 calls it `sessions`) so it cannot be
    confused with `auth_sessions`, which holds login state.
    """

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    companion_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    # clock_timestamp(), not now(): now() is frozen at transaction start, so rows
    # written in one transaction would tie and their recency order be arbitrary.
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class MessageRow(Base):
    """The `messages` table. `content` and `media_url` hold **ciphertext** (SPEC.md §7).

    A media URL is encrypted too: image URLs embed the user's prompt.
    """

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    media_url_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    token_count: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint("role IN ('user','assistant')", name="role_valid"),
        CheckConstraint("media_type IS NULL OR media_type IN ('image','video')", name="media_type_valid"),
        CheckConstraint(
            "(media_url_ciphertext IS NULL) = (media_type IS NULL)", name="media_url_matches_type"
        ),
        Index("ix_messages_session_id_created_at", "session_id", "created_at"),
    )


class MemoryFactRow(Base):
    """The `memory_facts` table: what a companion knows about its user (the semantic tier).

    `key` and `value` hold **ciphertext**: a fact such as "is recovering from a
    breakup" is exactly the sensitive chat content SPEC.md §7 says to encrypt.
    Matching against existing facts therefore happens in the application, which
    is fine at this scale (hundreds of facts per companion).
    """

    __tablename__ = "memory_facts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    companion_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    value_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(nullable=False)
    # SET NULL: deleting a conversation must not delete what the companion
    # learned from it. Memory has its own reset (S2.3.4).
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    pinned: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    user_edited: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("memory_facts.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint(
            "category IN ('identity','preference','relationship','event','goal','other')", name="category_valid"
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
    )


class EmailVerificationRow(Base):
    """The `email_verifications` table: one row per verification link sent. Hash only, like reset links."""

    __tablename__ = "email_verifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class PasswordResetRow(Base):
    """The `password_resets` table: one row per reset link sent. Only a **hash** of the token is stored, so a
    database leak does not hand out working reset links (the same reason sessions are stored hashed)."""

    __tablename__ = "password_resets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class SubscriptionRow(Base):
    """The `subscriptions` table (S4.1.2). No card data and no personal data: the processor holds those.

    `user_id` is `SET NULL`: a subscription is a financial record that must outlive an account, and the
    provider-side subscription must be cancelled when an account goes (there is no deletion feature yet).
    """

    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    # The user's cancellation is recorded here first, so it takes effect for them at once; if the processor could
    # not be told, this stays true and a sweep retries. A cancellation must never be lost to a processor outage.
    provider_cancel_pending: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint("status IN ('pending','active','past_due','expired')", name="status_valid"),
        UniqueConstraint("provider", "provider_ref", name="provider_ref_unique"),
    )


class InvoiceRow(Base):
    """The `invoices` table (S4.1.3): one row per charge, so a customer can see what they were billed and why.

    Holds no card data. `descriptor` is what appeared on their statement at the time: an unrecognised charge
    becomes a chargeback, so what we told them must be on record.
    """

    __tablename__ = "invoices"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    plan: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    descriptor: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="paid")
    # Idempotency: a redelivered webhook, or a retried checkout, must not create a second invoice.
    charge_ref: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    receipt_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint("status IN ('paid','disputed','refunded')", name="status_valid"),
        CheckConstraint("amount_cents >= 0", name="amount_non_negative"),
    )


class BillingEventRow(Base):
    """The `billing_events` table: webhook notifications already applied, so a redelivery is harmless."""

    __tablename__ = "billing_events"

    event_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class UsageEventRow(Base):
    """The `usage_events` table (S4.2.1): what each generation cost, per user. **Never** message text.

    `user_id` is `SET NULL`, not `CASCADE`: deleting an account must not erase what its usage cost,
    or the business's own cost accounting would silently shrink.
    """

    __tablename__ = "usage_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    units: Mapped[int] = mapped_column(nullable=False, server_default="0")
    cost_micros: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    priced: Mapped[bool] = mapped_column(nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('chat','image','video','memory_extraction','session_summary','media_intent','image_retry')", name="kind_valid"
        ),
        CheckConstraint("input_tokens >= 0 AND output_tokens >= 0 AND units >= 0 AND cost_micros >= 0", name="non_negative"),
        # "Cost per user for a period" is the headline query (S4.2.1), so this index is its whole point.
        Index("ix_usage_events_user_id_created_at", "user_id", "created_at"),
        Index("ix_usage_events_created_at", "created_at"),
    )


class CrisisEventRow(Base):
    """The `crisis_events` table (S3.2.2): that a crisis intervention happened. **Never** message text.

    The foreign keys are `SET NULL`, not `CASCADE`: deleting a user or a chat must not erase the
    record that an intervention took place, because the annual SB 243 report counts them.
    """

    __tablename__ = "crisis_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    category: Mapped[str | None] = mapped_column(String(16), nullable=True)
    signals: Mapped[list[str]] = mapped_column(ARRAY(String(40)), nullable=False, server_default="{}")
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp(), index=True
    )

    __table_args__ = (
        CheckConstraint("source IN ('user_message','model_reply')", name="source_valid"),
        CheckConstraint("level IS NULL OR level IN ('passive','active','imminent')", name="level_valid"),
        CheckConstraint("category IS NULL OR category IN ('suicide','self_harm')", name="category_valid"),
    )


class AgeVerificationRow(Base):
    """The `age_verifications` table: that a check happened and its outcome. **Never** identity data.

    No document, selfie, date of birth or name column exists on purpose; the vendor holds
    whatever it collected. One user can have several rows (a failed attempt, then a pass).
    """

    __tablename__ = "age_verifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vendor: Mapped[str] = mapped_column(String(32), nullable=False)
    vendor_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('pending','verified','failed')", name="status_valid"),
        UniqueConstraint("vendor", "vendor_ref", name="vendor_ref_unique"),
    )


class SessionSummaryRow(Base):
    """The `session_summaries` table: a rolling summary of the start of one chat session.

    `summary_ciphertext` holds **ciphertext**: a summary restates the user's
    private conversation. One row per session, rewritten as the session grows.
    `covers_to` is the `created_at` of the last message folded in, so the
    messages *after* it are exactly the ones still sent verbatim.
    """

    __tablename__ = "session_summaries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    companion_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    summary_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    covers_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    covers_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    message_count: Mapped[int] = mapped_column(nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )


class ShareEventRow(Base):
    """The `share_events` table (S5.4): a shared character was viewed, copied or reported. **Never** text.

    Both foreign keys are `SET NULL`: deleting the person or the character must not erase what a link brought in,
    or that someone reported it.
    """

    __tablename__ = "share_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    persona_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personas.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    new_account: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('view','copy','report')", name="kind_valid"),
        CheckConstraint("(kind = 'report') = (reason IS NOT NULL)", name="reason_only_on_reports"),
        Index("ix_share_events_occurred_at", "occurred_at"),
        Index("ix_share_events_persona_kind", "persona_id", "kind"),
    )
