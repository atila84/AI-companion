"""Score a REAL model's memory extraction with the recall eval scenarios (S2.4.1 follow-up).

The normal eval (`pytest tests/integration/recall_eval`) uses a scripted stand-in for the model, so it guards the
memory *pipeline* and can gate CI. This runs the same scripted conversations through a genuine model, so it measures
how well the *model* extracts, corrects and summarises. It is a measurement, not a gate: a small local model is
expected to miss some. Scenarios that tell the app which fact to edit/forget/pin by its scripted key are skipped,
because a real model chooses its own keys.

    cd backend && PYTHONPATH=. python ../scripts/recall_eval_real.py ollama/dolphin-llama3

Uses the test database (`TEST_DATABASE_URL`) and deletes the eval users it creates (cascading to their data).
"""

import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import get_settings
from src.personas.base import PersonaConfig
from src.services.provider_router import ProviderResolver
from tests.conftest import TEST_DATABASE_URL
from tests.integration.recall_eval.harness import format_report, run_scenario
from tests.integration.recall_eval.scenarios import SCENARIOS

KEYED = {"edit", "forget", "pin"}


async def main(model_id: str) -> int:
    """Run every scenario that does not depend on scripted keys; print the scorecard."""
    provider, config, _ = ProviderResolver(get_settings()).resolve(model_id, PersonaConfig())
    runnable = [s for s in SCENARIOS if not any(a.kind in KEYED for x in s.sessions for a in x.before)]
    skipped = [s.name for s in SCENARIOS if s not in runnable]
    engine = create_async_engine(TEST_DATABASE_URL)
    results = []
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:  # type: AsyncSession
        for scenario in runnable:
            print(f"running {scenario.name} ...", file=sys.stderr, flush=True)
            results.append(await run_scenario(db, scenario, real=(provider, config.model)))
        # The harness commits for real (outside pytest's rolled-back session), so remove what it created.
        await db.execute(text("delete from users where email like 'eval-%@example.com' or email like 'bystander-%@example.com'"))
        await db.commit()
    await engine.dispose()
    print(f"\nmodel: {model_id}\n" + format_report(results))
    if skipped:
        print("skipped (need scripted keys): " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "ollama/dolphin-llama3")))
