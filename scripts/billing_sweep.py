#!/usr/bin/env python3
"""Housekeeping for subscriptions: run from cron every few minutes (S4.1.2, S4.1.3).

Usage, from `backend/` with the virtualenv active:

    PYTHONPATH=. python ../scripts/billing_sweep.py

It does three things, each safe to repeat:
  1. ends subscriptions whose paid access has run out (a lost renewal webhook cannot give free access forever);
  2. tells the payment processor about cancellations it has not heard yet (a cancellation is never lost to an outage);
  3. sends receipts that never went out (a mail outage, or a crash after the charge).
"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db import build_engine
from src.repositories.subscription_repository import SubscriptionRepository
from src.services.billing.providers import build_billing_provider
from src.services.billing.service import BillingService
from src.services.email.mailer import build_mailer


async def main() -> None:
    settings = get_settings()
    engine = build_engine(settings)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            service = BillingService(
                SubscriptionRepository(session), build_billing_provider(settings), settings, session.commit, build_mailer(settings)
            )
            print(f"expired: {await service.sweep_expired()}")
            print(f"cancellations sent to the processor: {await service.retry_provider_cancellations()}")
            print(f"receipts sent: {await service.retry_unsent_receipts()}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
