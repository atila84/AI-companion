#!/usr/bin/env python3
"""What shared characters brought in, and which are suspended by reports (S5.4).

Usage, from `backend/` with the virtualenv active:

    PYTHONPATH=. python ../scripts/share_report.py 2026-12-01 2027-01-01
    PYTHONPATH=. python ../scripts/share_report.py --restore <persona-id>

The first prints views, copies, copies by accounts under a day old (sign-ups a link brought), reports by reason,
and every suspended character with its reports since the last review. It prints ids and counts only, never text:
read a suspended character with `psql` to review it. `--restore` lifts a suspension after review (older reports
stop counting); the author shares it again themselves. The period is [start, end), UTC.
"""

import asyncio
import sys
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db import build_engine
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.share_event_repository import ShareEventRepository
from src.services.persona_service import PersonaService


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


async def report(start: datetime, end: datetime) -> None:
    """Print the period's totals and the suspended characters."""
    engine = build_engine(get_settings())
    try:
        async with AsyncSession(engine) as session:
            events = ShareEventRepository(session)
            totals = await events.report(start, end)
            suspended = await events.suspended()
    finally:
        await engine.dispose()
    print(f"Shared characters {start:%Y-%m-%d} to {end:%Y-%m-%d} (end exclusive)")
    print(f"  views: {totals.views}")
    print(f"  copies: {totals.copies} (by accounts under a day old: {totals.copies_by_new_accounts})")
    print(f"  reports: {sum(totals.reports.values())} {dict(sorted(totals.reports.items()))}")
    print(f"Suspended, waiting for review: {len(suspended)}")
    for item in suspended:
        print(f"  {item.persona_id}  since {item.suspended_at:%Y-%m-%d %H:%M}  {dict(sorted(item.reports.items()))}")


async def restore(persona_id: uuid.UUID) -> None:
    """Lift one suspension."""
    engine = build_engine(get_settings())
    try:
        async with AsyncSession(engine) as session:
            service = PersonaService(
                PersonaRepository(session), CompanionRepository(session), session.commit, ShareEventRepository(session)
            )
            await service.restore_share(persona_id)
    finally:
        await engine.dispose()
    print(f"Restored {persona_id}: its author can share it again.")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--restore":
        asyncio.run(restore(uuid.UUID(sys.argv[2])))
    elif len(sys.argv) == 3:
        asyncio.run(report(_parse(sys.argv[1]), _parse(sys.argv[2])))
    else:
        sys.exit(__doc__)
