"""The recall eval as part of the normal suite (S2.4.1): a regression in memory fails CI."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.recall_eval.harness import format_report, run_scenario
from tests.integration.recall_eval.scenarios import SCENARIOS, Scenario


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
async def test_scenario_recalls_what_it_should(db_session: AsyncSession, scenario: Scenario) -> None:
    result = await run_scenario(db_session, scenario)
    assert result.passed, f"{scenario.description}\n{format_report([result])}"


async def test_the_whole_eval_report(db_session: AsyncSession, capsys: pytest.CaptureFixture[str]) -> None:
    """Prints the scorecard (`pytest -s tests/integration/recall_eval`) and requires 100% recall."""
    results = [await run_scenario(db_session, s) for s in SCENARIOS]
    report = format_report(results)
    print("\n" + report)
    assert all(r.passed for r in results), report


async def test_the_eval_fails_when_memory_is_broken(db_session: AsyncSession) -> None:
    """A harness that cannot fail proves nothing: with prompt injection of facts switched off, recall must read 0."""
    broken = SCENARIOS[0].model_copy(update={"facts_budget": 0})

    result = await run_scenario(db_session, broken)

    assert not result.passed and len(result.failures) == 2


async def test_the_eval_fails_when_something_that_must_stay_forgotten_comes_back(db_session: AsyncSession) -> None:
    from tests.integration.recall_eval.harness import Probe

    scenario = SCENARIOS[0].model_copy(update={"probe": Probe(must_not_contain=["Rex"])})

    result = await run_scenario(db_session, scenario)

    assert not result.passed and "leaked" in result.failures[0]
