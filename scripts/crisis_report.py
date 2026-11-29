#!/usr/bin/env python3
"""Count crisis interventions for a period (California SB 243 annual report, first due 1 Jul 2027).

Usage, from `backend/` with the virtualenv active:

    PYTHONPATH=. python ../scripts/crisis_report.py 2026-07-01 2027-07-01

Prints totals only: interventions by level and category and the number of distinct signed-in users.
It reads `crisis_events`, which never holds message text, so the output contains none either.
The period is [start, end): `end` is exclusive. Dates are UTC.
"""

import asyncio
import sys
from datetime import datetime, timezone

from src.config import get_settings
from src.db import build_engine
from src.repositories.crisis_event_repository import CrisisEventRepository
from sqlalchemy.ext.asyncio import AsyncSession


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


async def main(start: datetime, end: datetime) -> None:
    engine = build_engine(get_settings())
    try:
        async with AsyncSession(engine) as session:
            report = await CrisisEventRepository(session).report(start, end)
    finally:
        await engine.dispose()
    print(f"Crisis interventions {start:%Y-%m-%d} to {end:%Y-%m-%d} (end exclusive)")
    print(f"  total: {report.total}")
    print(f"  distinct signed-in users: {report.distinct_users}")
    for name, counts in (("by level", report.by_level), ("by category", report.by_category)):
        print(f"  {name}:")
        for key in sorted(counts):
            print(f"    {key}: {counts[key]}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    asyncio.run(main(_parse(sys.argv[1]), _parse(sys.argv[2])))
