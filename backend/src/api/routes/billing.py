"""Billing routes (S4.1.2): see the plans, subscribe, and receive the processor's webhooks."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field

from src.api.cookies import require_csrf
from src.api.deps import get_billing_service, get_current_user
from src.models.auth import UserPublic
from src.models.billing import BillingStatus, SubscriptionStatus
from src.services.billing.base import BillingUnavailableError, WebhookVerificationError
from src.services.billing.service import (
    AlreadySubscribedError,
    BillingService,
    PlanNotFoundError,
    UnknownSubscriptionError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/billing", tags=["billing"])


class CheckoutRequest(BaseModel):
    """Body of `POST /api/billing/checkout`."""

    model_config = ConfigDict(extra="forbid")

    plan: str = Field(min_length=1, max_length=32, description="A plan id from `GET /api/billing`.")


class CheckoutResult(BaseModel):
    """Where a started checkout stands."""

    status: SubscriptionStatus
    redirect_url: str | None = Field(description="Hosted payment page to send the user to, if payment is not already taken.")


@router.get("")
async def billing_status(
    user: UserPublic = Depends(get_current_user), service: BillingService = Depends(get_billing_service)
) -> BillingStatus:
    """The signed-in user's plan, subscription and the plans on offer. `available: false` when billing is not set up."""
    return await service.status(user.id)


@router.post("/checkout", dependencies=[Depends(require_csrf)])
async def start_checkout(
    body: CheckoutRequest,
    user: UserPublic = Depends(get_current_user),
    service: BillingService = Depends(get_billing_service),
) -> CheckoutResult:
    """Subscribe to a plan. 404 unknown plan, 409 already subscribed, 503 billing not set up."""
    try:
        state, url = await service.subscribe(user.id, body.plan)
    except PlanNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plan not found") from None
    except AlreadySubscribedError:
        raise HTTPException(status.HTTP_409_CONFLICT, "already_subscribed") from None
    except BillingUnavailableError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "billing_unavailable") from None
    return CheckoutResult(status=state, redirect_url=url)


@router.post("/webhook")
async def webhook(request: Request, service: BillingService = Depends(get_billing_service)) -> dict[str, str]:
    """Receive a payment processor notification.

    Public (no cookie, no CSRF: the processor is not a browser), so authenticity rests entirely on the
    signature, which is verified before anything is read. A bad signature changes nothing and answers 400
    without saying why.
    """
    body = await request.body()
    try:
        result = await service.handle_webhook(dict(request.headers), body)
    except WebhookVerificationError as exc:
        logger.warning("billing webhook rejected: %s", type(exc).__name__)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_webhook") from None
    except UnknownSubscriptionError:
        # Authentic but early: an error status makes the processor redeliver once the subscription exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown_subscription") from None
    return {"result": result}
