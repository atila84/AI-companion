#!/usr/bin/env python3
"""Per-user generation cost for a period (S4.2.1, `VISION.md` §5: margin inverts at ~6x median usage).

Usage, from `backend/` with the virtualenv active:

    PYTHONPATH=. python ../scripts/usage_report.py 2026-11-01 2026-12-01 [--top 20]

Prints each user's estimated cost, most expensive first, split by kind (chat, image, video, memory
extraction, session summary), plus the median and the users above 3x the median (the trigger for fair-use
limits, open decision #1). Costs are **estimates** from `services/usage/pricing.py`; a cost marked `+` rests
on at least one unpriced event, so it is a floor. It reads `usage_events`, which never holds message text.
The period is [start, end): `end` is exclusive. Dates are UTC.
"""

import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db import build_engine
from src.repositories.usage_repository import UsageRepository


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


async def main(start: datetime, end: datetime, top: int) -> None:
    engine = build_engine(get_settings())
    try:
        async with AsyncSession(engine) as session:
            rows = await UsageRepository(session).cost_by_user(start, end)
    finally:
        await engine.dispose()

    totals: dict[object, int] = defaultdict(int)
    floors: set[object] = set()
    kinds: dict[object, dict[str, int]] = defaultdict(dict)
    for row in rows:
        totals[row.user_id] += row.cost_micros
        kinds[row.user_id][row.kind] = row.cost_micros
        if row.unpriced_events:
            floors.add(row.user_id)

    ranked = sorted(totals.items(), key=lambda item: -item[1])
    named = [micros for user, micros in ranked if user is not None]
    mid = median(named) if named else 0
    print(f"Usage {start:%Y-%m-%d} to {end:%Y-%m-%d} (end exclusive): {len(named)} users, "
          f"${sum(totals.values()) / 1e6:,.2f} total (estimated)")
    print(f"median user ${mid / 1e6:,.4f}; 3x median ${3 * mid / 1e6:,.4f}")
    for user, micros in ranked[:top]:
        label = "(anonymous)" if user is None else str(user)
        flag = " +" if user in floors else ""
        over = "  <-- above 3x median" if user is not None and mid and micros > 3 * mid else ""
        split = ", ".join(f"{k} ${v / 1e6:,.4f}" for k, v in sorted(kinds[user].items(), key=lambda kv: -kv[1]))
        print(f"  {label:<38} ${micros / 1e6:>9,.4f}{flag}  [{split}]{over}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Per-user generation cost for a period.")
    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()
    asyncio.run(main(_parse(args.start), _parse(args.end), args.top))
