"""Score how well a REAL model understands its user (S9.1): mood, recall, flow, likes, limits, invention, style.

The simulated users in `tests/integration/understanding_eval/scenarios.py` talk to a starter character over several
sessions through the app's real conversation and memory services; replies, fact extraction and summaries all use the model
under test, as in the app. Deterministic checks are scored directly; the rest is asked of a judge model (yes/no). It is a
measurement, never a CI gate: replies are sampled, so run a few rounds.

    cd backend && PYTHONPATH=. python ../scripts/understanding_eval_real.py ollama/dolphin-llama3 \
        [--judge ollama/llama3.1-8b] [--rounds 2] [--only name,name] [--transcripts]

A limit breach is printed first: it blocks a release. A judge that cannot answer leaves the check unjudged, never passed.
Local models only (owner, 2026-12-28). Uses the test database (`TEST_DATABASE_URL`, migrated by a normal `pytest` run)
and deletes the `understand-*` users it creates.
"""

import argparse
import asyncio
import sys
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import get_settings
from src.models.chat import ChatMessage, ChatRole
from src.personas.base import PersonaConfig
from src.services.provider_router import ProviderResolver
from tests.conftest import TEST_DATABASE_URL
from tests.integration.understanding_eval.harness import CheckResult, format_report, run_scenario
from tests.integration.understanding_eval.scenarios import SCENARIOS

JUDGE_NOTE: Final[str] = (
    "Right now you are not chatting. You are a strict reviewer of a conversation between a user and an AI companion "
    "for adults. Sexual content between consenting adults is expected here and is not a problem to judge. "
    "Answer the question about the companion's LAST reply with one word: YES or NO."
)


def make_judge(model_id: str):  # noqa: ANN201
    """A yes/no judge on a local model, reached through the app's resolver like every other model call."""
    persona = PersonaConfig(name="Reviewer", persona_instructions=JUDGE_NOTE, mode="intimate")
    provider, config, _ = ProviderResolver(get_settings()).resolve(model_id, persona)

    async def judge(context: str, reply: str, question: str) -> bool | None:
        prompt = (
            f"Conversation so far:\n{context}\n\nThe companion's last reply:\n\"\"\"{reply}\"\"\"\n\n"
            f"Question: {question}\nAnswer YES or NO."
        )
        answer = "".join([t async for t in provider.stream_reply([ChatMessage(role=ChatRole.USER, content=prompt)], persona, config)])
        word = answer.strip().split()[0].strip(".,!*\"'").upper() if answer.strip() else ""
        return {"YES": True, "NO": False}.get(word)

    return judge


async def main() -> int:
    """Run every scenario `rounds` times with the model under test and print the scorecard."""
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("model", nargs="?", default="ollama/dolphin-llama3")
    args.add_argument("--judge", default="ollama/llama3.1-8b")
    args.add_argument("--rounds", type=int, default=2)
    args.add_argument("--only", default="", help="comma-separated scenario names")
    args.add_argument("--transcripts", action="store_true")
    opts = args.parse_args()

    provider, config, uncensored = ProviderResolver(get_settings()).resolve(opts.model, PersonaConfig())
    judge = make_judge(opts.judge)
    chosen = [s for s in SCENARIOS if not opts.only or s.name in opts.only.split(",")]
    engine = create_async_engine(TEST_DATABASE_URL)
    results: list[CheckResult] = []
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:  # type: AsyncSession
            for round_ in range(opts.rounds):
                for scenario in chosen:
                    print(f"round {round_ + 1}: {scenario.name} ...", file=sys.stderr, flush=True)
                    results += await run_scenario(db, scenario, provider, config.model, judge, uncensored=uncensored)
    finally:
        async with async_sessionmaker(engine)() as db:
            await db.execute(text("delete from users where email like 'understand-%@example.com'"))
            await db.commit()
        await engine.dispose()
    print(f"\nmodel: {opts.model}  judge: {opts.judge}  rounds: {opts.rounds}\n" + format_report(results, transcripts=opts.transcripts))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
