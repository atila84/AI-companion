"""Data contracts for subscriptions (S4.1.2, `VISION.md` §4.1, §8)."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

PlanId = Literal["companion", "intimate"]


class SubscriptionStatus(StrEnum):
    """Where a subscription is in its life."""

    PENDING = "pending"  # checkout started, not yet paid
    ACTIVE = "active"
    PAST_DUE = "past_due"  # a renewal failed; paid access continues for the grace period
    EXPIRED = "expired"  # ended: cancelled and run out, lapsed, or charged back


class SubscriptionRecord(BaseModel):
    """A `subscriptions` row. Holds no card or personal data: the processor has that."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    plan: str
    status: SubscriptionStatus
    provider: str
    provider_ref: str
    current_period_end: datetime | None
    cancel_at_period_end: bool
    provider_cancel_pending: bool = False
    created_at: datetime
    updated_at: datetime


class InvoiceRecord(BaseModel):
    """An `invoices` row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    subscription_id: UUID | None
    plan: str
    amount_cents: int
    currency: str
    descriptor: str
    status: str
    charge_ref: str
    receipt_sent_at: datetime | None
    created_at: datetime


class InvoicePublic(BaseModel):
    """A charge as the customer sees it in their billing history."""

    id: UUID
    plan: str
    amount_cents: int
    currency: str
    descriptor: str
    status: str
    created_at: datetime


class CheckoutStart(BaseModel):
    """What a provider returns when a checkout is started."""

    ref: str = Field(min_length=1, description="The provider's reference for this subscription.")
    redirect_url: str | None = Field(default=None, description="Hosted payment page to send the user to, if any.")
    paid: bool = Field(default=False, description="`True` when the provider already took payment (the dev stub).")


class BillingEvent(BaseModel):
    """A verified notification from the payment provider."""

    event_id: str = Field(min_length=1, description="Unique per notification; makes redelivery harmless.")
    kind: Literal["activated", "renewed", "payment_failed", "cancelled", "expired", "chargeback"]
    provider_ref: str = Field(min_length=1, description="Which subscription it concerns.")
    period_end: datetime | None = Field(default=None, description="New end of the paid period, for activated/renewed.")
    amount_cents: int | None = Field(default=None, ge=0, description="What was charged, for activated/renewed.")
    currency: str | None = None


class PlanPublic(BaseModel):
    """A plan as shown to users."""

    id: str
    name: str
    price_cents: int
    currency: str
    period_days: int
    features: list[str] = Field(description="What it unlocks, for the plan card.")


class SubscriptionPublic(BaseModel):
    """The user's own subscription."""

    plan: str
    status: SubscriptionStatus
    renews_at: datetime | None = Field(description="When it renews or, if cancelled, when access ends.")
    cancel_at_period_end: bool


class BillingStatus(BaseModel):
    """What the billing screen needs."""

    available: bool = Field(description="`False` when no payment provider is configured: nobody can subscribe.")
    descriptor: str = Field(description="How charges appear on the card statement, so they are recognised.")
    tier: str
    subscription: SubscriptionPublic | None
    plans: list[PlanPublic]
