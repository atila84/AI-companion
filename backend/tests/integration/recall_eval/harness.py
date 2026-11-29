"""A recall eval for the memory stack (S2.4.1), in the spirit of LoCoMo: scripted multi-session
conversations with known facts, then a later session is probed for what the companion should
(and should not) know.

What it measures is the **memory pipeline**, not a model's intelligence: extraction output ->
reconciliation -> encrypted storage -> session summaries -> prompt assembly under a token
budget -> user controls (edit, forget, pin, pause, reset). The model is a deterministic stand-in
that returns exactly the facts each scripted turn is annotated with, so the result is stable
enough to gate CI, and any change in the pipeline that loses, resurrects or leaks knowledge
shows up as a failed probe. Everything else (Postgres, encryption, the real services) is real.
"""

import json
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.companion import CreateCompanionRequest
from src.models.chat import ChatMessage, ChatRequest, ChatRole, StreamChunk, StreamChunkType
from src.models.memory import MemorySettings
from src.personas.base import PersonaConfig, compose_system_prompt
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository, MemoryUnitOfWork
from src.repositories.message_repository import MessageRepository
from src.repositories.summary_repository import SessionSummaryRepository, SummaryUnitOfWork
from src.repositories.user_repository import UserRepository
from src.services.companion_service import CompanionService
from src.services.conversation_service import ConversationService
from src.services.memory_assembly import estimate_tokens
from src.services.memory_extraction import EXTRACTOR_PERSONA, MemoryExtractor
from src.services.memory_service import MemoryService
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.session_summary import SUMMARIZER_PERSONA, SessionSummarizer
from tests.conftest import TEST_ENCRYPTION_KEY

CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


class FactSpec(BaseModel):
    """A fact the scripted extractor 'model' reports for a turn."""

    key: str
    value: str
    category: str = "other"
    action: Literal["add", "update", "delete"] = "add"
    #: For update/delete: the key of the known fact it refers to (resolved to the number shown to the model).
    target_key: str | None = None


class Turn(BaseModel):
    """One user message. `learns` is what the scripted model extracts from it."""

    says: str = Field(min_length=12)
    learns: list[FactSpec] = []


class UserAction(BaseModel):
    """Something the user does in the memory screen between sessions."""

    kind: Literal["edit", "forget", "pin", "reset", "pause", "resume"]
    key: str | None = None
    value: str | None = None


class SessionScript(BaseModel):
    """One chat session. `before` runs first; `close` simulates the user leaving it."""

    turns: list[Turn]
    before: list[UserAction] = []
    close: bool = True


class Probe(BaseModel):
    """What a later session's prompt must and must not contain."""

    ask: str = "Do you remember me?"
    must_contain: list[str] = []
    must_not_contain: list[str] = []
    #: Upper bound on the estimated tokens of memory-derived prompt text (facts + recall + summary).
    max_memory_tokens: int | None = None


class Scenario(BaseModel):
    """A named, scripted multi-session test of recall."""

    name: str
    description: str
    sessions: list[SessionScript]
    probe: Probe
    #: Another user's conversations, run first, to prove nothing leaks across users.
    bystander: list[SessionScript] = []
    #: The same user's conversations with a second companion, run first, to prove companions do not share memory.
    sibling: list[SessionScript] = []
    facts_budget: int = 400
    episodic_budget: int = 600


class ScenarioResult(BaseModel):
    """Outcome of one scenario."""

    name: str
    passed: bool
    checks: int
    failures: list[str]
    memory_tokens: int


class EvalModel(CompanionModelProvider):
    """Deterministic stand-in for the extractor and summarizer models."""

    def __init__(self, turns: list[Turn]) -> None:
        self._by_text = {t.says: t for t in turns}
        assert len(self._by_text) == len(turns), "every scripted `says` must be unique"

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        prompt = messages[-1].content
        if persona.name == SUMMARIZER_PERSONA.name:
            said = re.findall(r"^USER: (.*)$", prompt.split("<new_messages>")[1], flags=re.M)
            yield "Earlier they discussed: " + " | ".join(said)
        elif persona.name == EXTRACTOR_PERSONA.name:
            yield json.dumps({"facts": self._extract(prompt)})
        else:  # pragma: no cover - the eval only wires these two
            raise AssertionError(f"unexpected persona {persona.name}")

    def _extract(self, prompt: str) -> list[dict[str, Any]]:
        said = re.search(r"<excerpt>\nUSER: (.*)\nASSISTANT:", prompt, flags=re.S)
        turn = self._by_text.get(said.group(1).strip()) if said else None
        if turn is None:
            return []
        known = {m.group(2): int(m.group(1)) for m in re.finditer(r"^\[(\d+)\] ([^:]+):", prompt, flags=re.M)}
        out: list[dict[str, Any]] = []
        for spec in turn.learns:
            fact: dict[str, Any] = {
                "category": spec.category, "key": spec.key, "value": spec.value,
                "confidence": 0.9, "action": spec.action,
            }
            if spec.action != "add":
                fact["target"] = known.get(spec.target_key or spec.key)
            out.append(fact)
        return out


class _Resolver:
    def __init__(self, provider: CompanionModelProvider, model: str = "eval") -> None:
        self._provider, self._model = provider, model

    def resolve(self, model_id: str | None, persona: PersonaConfig):  # noqa: ANN201
        return self._provider, ProviderConfig(model=self._model), False


class _Chat:
    """Records the persona (hence the system prompt) the real chat engine would have been given."""

    def __init__(self) -> None:
        self.persona: PersonaConfig | None = None

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        self.persona = persona
        yield StreamChunk(type=StreamChunkType.TOKEN, content="Noted, thank you for telling me that.")
        yield StreamChunk(type=StreamChunkType.DONE)


class _World:
    """One user, their companion and every real service wired over a shared (rolled-back) session."""

    def __init__(
        self, db: AsyncSession, email: str, turns: list[Turn], facts_budget: int, episodic_budget: int,
        real: tuple[CompanionModelProvider, str] | None = None,
    ) -> None:
        self.db, self.email, self._real = db, email, real
        self.chat = _Chat()
        # Coroutines, run one at a time by `settle`: production gives each background task its own
        # database session, but this harness shares one, which must not be used concurrently.
        self.pending: list[Any] = []
        self.user_id: uuid.UUID
        self._turns, self._budgets = turns, (facts_budget, episodic_budget)

    async def setup(self) -> None:
        db = self.db
        self.user_id = (await UserRepository(db).create(email=self.email, password_hash=None)).id

        async def commit() -> None:
            await db.commit()

        self.companions = CompanionService(CompanionRepository(db), PersonaRepository(db), commit)
        self.companion = await self.companions.primary_companion(self.user_id)
        self.facts = MemoryRepository(db, CIPHER)
        messages, summaries = MessageRepository(db, CIPHER), SessionSummaryRepository(db, CIPHER)
        self.sessions = ChatSessionRepository(db)
        # Scripted stand-in by default; with `real`, the extractor and summarizer are a genuine model.
        resolver, model = (_Resolver(*self._real) if self._real else _Resolver(EvalModel(self._turns))), None

        @asynccontextmanager
        async def memory_scope() -> AsyncIterator[MemoryUnitOfWork]:
            yield MemoryUnitOfWork(db, self.facts)

        @asynccontextmanager
        async def summary_scope() -> AsyncIterator[SummaryUnitOfWork]:
            yield SummaryUnitOfWork(db, messages, summaries)

        def spawn(coro: Any, name: str) -> None:
            self.pending.append(coro)

        history_limit = 50
        self.conversation = ConversationService(
            self.sessions, messages, self.chat, commit, history_limit,  # type: ignore[arg-type]
            memory=MemoryExtractor(resolver, memory_scope, model_id=model, timeout_seconds=10),  # type: ignore[arg-type]
            spawn=spawn, facts=self.facts, memory_budget_tokens=self._budgets[0],
            summaries=summaries,
            summarizer=SessionSummarizer(  # type: ignore[arg-type]
                resolver, summary_scope, history_limit=history_limit, batch=20, model_id=None, timeout_seconds=10
            ),
            recall_budget_tokens=self._budgets[1],
        )
        self.memory = MemoryService(self.companions, self.facts, commit, summaries)

    async def settle(self) -> None:
        """Wait for background extraction/summarising, as a real server would have finished by the next day."""
        while self.pending:
            await self.pending.pop(0)

    async def act(self, action: UserAction) -> None:
        if action.kind == "reset":
            await self.memory.reset(self.user_id)
        elif action.kind in ("pause", "resume"):
            await self.memory.set_settings(self.user_id, MemorySettings(enabled=action.kind == "resume"))
        else:
            fact = next(f for f in await self.memory.list_facts(self.user_id) if f.key == action.key)
            if action.kind == "forget":
                await self.memory.forget(self.user_id, fact.id)
            elif action.kind == "edit":
                await self.memory.update(self.user_id, fact.id, value=action.value)
            else:
                await self.memory.update(self.user_id, fact.id, pinned=True)

    async def with_sibling(self, scripts: list[SessionScript]) -> None:
        """Run these conversations with a second companion of the same user, then come back to the first."""
        first = self.companion
        made = await self.companions.create(self.user_id, CreateCompanionRequest(persona_id=first.persona_id, name="Sibling"))
        self.companion = await self.companions.resolve(self.user_id, made.id)
        for script in scripts:
            await self.session(script)
        self.companion = first

    async def session(self, script: SessionScript) -> None:
        for action in script.before:
            await self.act(action)
        record = await self.sessions.add(companion_id=self.companion.id, title="eval")
        await self.db.commit()
        persona = await self.companions.chat_persona(self.user_id, self.companion.id)
        for turn in script.turns:
            await self.say(record.id, turn.says, persona)
        if script.close:
            await self.conversation.close_session(self.user_id, record.id, persona)
            await self.settle()

    async def say(self, session_id: uuid.UUID, text: str, persona: PersonaConfig) -> None:
        request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)], session_id=session_id)
        prepared = await self.conversation.prepare_turn(self.user_id, request)
        _ = [chunk async for chunk in self.conversation.stream_turn(prepared, persona)]
        await self.settle()

    async def probe(self, ask: str) -> tuple[str, int]:
        """Start a fresh session and return the system prompt the model would receive, plus its memory part's size."""
        record = await self.sessions.add(companion_id=self.companion.id, title="probe")
        await self.db.commit()
        persona = await self.companions.chat_persona(self.user_id, self.companion.id)
        await self.say(record.id, ask, persona)
        seen = self.chat.persona
        assert seen is not None
        memory_text = "\n".join(p for p in (seen.memory_block, seen.earlier_sessions, seen.session_summary) if p)
        return compose_system_prompt(seen), estimate_tokens(memory_text)


async def run_scenario(
    db: AsyncSession, scenario: Scenario, real: tuple[CompanionModelProvider, str] | None = None
) -> ScenarioResult:
    """Run one scenario end to end and score its probe.

    Args:
        db: A session whose writes are rolled back afterwards.
        scenario: The scripted conversations and the probe.
        real: `(provider, model name)` to run extraction and summaries on a real model instead of the scripted
            stand-in. That measures the *model's* extraction quality (`scripts/recall_eval_real.py`); it is not a gate.

    Returns:
        Which checks held, with a human-readable line per failure.
    """
    everyone = [t for s in (*scenario.sessions, *scenario.bystander, *scenario.sibling) for t in s.turns]
    tag = uuid.uuid4().hex[:8]
    if scenario.bystander:
        other = _World(db, f"bystander-{tag}@example.com", everyone, scenario.facts_budget, scenario.episodic_budget, real)
        await other.setup()
        for script in scenario.bystander:
            await other.session(script)
    world = _World(db, f"eval-{tag}@example.com", everyone, scenario.facts_budget, scenario.episodic_budget, real)
    await world.setup()
    if scenario.sibling:
        await world.with_sibling(scenario.sibling)
    for script in scenario.sessions:
        await world.session(script)
    prompt, memory_tokens = await world.probe(scenario.probe.ask)

    lowered, failures, checks = prompt.lower(), [], 0
    for needle in scenario.probe.must_contain:
        checks += 1
        if real and ": " in needle:
            needle = needle.split(": ", 1)[1]  # a real model chooses its own key ("dog_name"); only the value is scripted
        if needle.lower() not in lowered:
            failures.append(f"forgot: expected {needle!r} in the prompt")
    for needle in scenario.probe.must_not_contain:
        checks += 1
        if needle.lower() in lowered:
            failures.append(f"leaked/resurrected: {needle!r} must not be in the prompt")
    if scenario.probe.max_memory_tokens is not None:
        checks += 1
        if memory_tokens > scenario.probe.max_memory_tokens:
            failures.append(f"budget: {memory_tokens} memory tokens > {scenario.probe.max_memory_tokens}")
    return ScenarioResult(
        name=scenario.name, passed=not failures, checks=checks, failures=failures, memory_tokens=memory_tokens
    )


def format_report(results: list[ScenarioResult]) -> str:
    """Render results as a table, plus an overall recall figure."""
    lines = [f"{'scenario':<34} {'checks':>6}  result"]
    for r in results:
        lines.append(f"{r.name:<34} {r.checks:>6}  {'PASS' if r.passed else 'FAIL: ' + '; '.join(r.failures)}")
    total = sum(r.checks for r in results)
    failed = sum(len(r.failures) for r in results)
    lines.append(f"recall: {total - failed}/{total} checks ({(total - failed) / total:.0%})" if total else "no checks")
    return "\n".join(lines)
