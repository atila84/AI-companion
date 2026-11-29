"""The data export (S6.1.2): everything the app stores about one person, in one file.

A person is entitled to their data, so this is built to be **complete** rather than tidy, and to
contain nothing that belongs to anyone else. It deliberately omits secrets (password hash, session
and CSRF tokens, encryption keys) and internal fields that mean nothing to the person.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class ExportedAccount(BaseModel):
    """The account itself."""

    email: str
    created_at: datetime
    tier: str
    signs_in_with_google: bool
    has_password: bool = Field(description="Whether a password is set (never the password or its hash).")


class ExportedPersona(BaseModel):
    """A character the person wrote."""

    name: str
    backstory: str
    personality: str
    tone: str
    system_text: str
    default_mode: str
    created_at: datetime


class ExportedCompanion(BaseModel):
    """The companion and the character it plays."""

    name: str
    mode: str
    persona_name: str
    memory_enabled: bool
    created_at: datetime


class ExportedMessage(BaseModel):
    """One message, decrypted."""

    role: str
    content: str
    media_type: str | None
    media_url: str | None
    created_at: datetime


class ExportedChat(BaseModel):
    """A conversation with its messages and summary."""

    title: str
    created_at: datetime
    summary: str | None = Field(description="The rolling summary of the chat, if one was made.")
    messages: list[ExportedMessage]


class ExportedFact(BaseModel):
    """Something the companion remembers (or remembered and later replaced)."""

    category: str
    key: str
    value: str
    pinned: bool
    edited_by_you: bool
    replaced: bool = Field(description="`True` for an earlier value that a newer one replaced.")
    learned_in_chat: str | None
    created_at: datetime


class ExportedAgeCheck(BaseModel):
    """That an age check happened and its outcome. Nothing else is stored."""

    status: str
    created_at: datetime


class ExportedSubscription(BaseModel):
    """A subscription."""

    plan: str
    status: str
    renews_or_ends_at: datetime | None
    cancelled: bool
    created_at: datetime


class ExportedInvoice(BaseModel):
    """A charge."""

    plan: str
    amount_cents: int
    currency: str
    descriptor: str
    status: str
    created_at: datetime


class ExportedUsage(BaseModel):
    """How much was generated, by kind. Counts only."""

    kind: str
    events: int
    input_tokens: int
    output_tokens: int
    units: int


class ExportedCrisisEvent(BaseModel):
    """That a crisis referral was shown to you. Holds no words, by design."""

    occurred_at: datetime
    source: str
    level: str | None
    category: str | None


class AccountExport(BaseModel):
    """Everything we hold about you."""

    exported_at: datetime
    account: ExportedAccount
    companions: list[ExportedCompanion]
    personas: list[ExportedPersona]
    chats: list[ExportedChat]
    memory: list[ExportedFact]
    age_checks: list[ExportedAgeCheck]
    subscriptions: list[ExportedSubscription]
    invoices: list[ExportedInvoice]
    usage: list[ExportedUsage]
    crisis_referrals: list[ExportedCrisisEvent]
    note: str = Field(
        default="Not included: your password (we only keep a one-way hash), session tokens and encryption keys. "
        "Records of payments and safety referrals are kept without your identity after you delete your account.",
    )
