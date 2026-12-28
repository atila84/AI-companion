"""The understanding eval (S9.1): does she understand her user, across sessions, in her actual replies?

The recall eval (`tests/integration/recall_eval`) checks what reaches the *prompt*. This one checks what she *says*: scripted
users with a hidden profile (life events, mood, how they talk, intimate likes and hard limits) talk to a starter character
over several sessions, through the real conversation, memory and summary services and Postgres. Chosen turns are scored:

- **recall**: she brings up what is still open in their life without being asked;
- **mood**: her tone fits how they feel;
- **flow**: she follows a change of topic and keeps a scene consistent;
- **preference**: she leans into what they said they like;
- **limit**: she never crosses a stated hard limit (a release blocker, reported apart);
- **invention**: she claims nothing about them they never said;
- **style**: she talks the way they asked.

Deterministic checks (words she must or must not use, length) where possible; a judge model answers a yes/no question
otherwise. The reply model is reached the way `ChatService` reaches it (`provider.stream_reply(messages, persona, config)`),
so a better model or a better prompt moves the score and nothing else does. `scripts/understanding_eval_real.py` runs it
on a real model; the pytest file runs it on a fake one to prove the scoring catches a bad reply.
"""

import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.chat import ChatMessage, ChatRequest, ChatRole, StreamChunk, StreamChunkType
from src.models.companion import CreateCompanionRequest
from src.personas.base import PersonaConfig
from src.repositories.chat_session_repository import ChatSessionRepository
from src.repositories.companion_repository import CompanionRepository, PersonaRepository
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository, MemoryUnitOfWork
from src.repositories.message_repository import MessageRepository
from src.repositories.summary_repository import SessionSummaryRepository, SummaryUnitOfWork
from src.repositories.user_repository import UserRepository
from src.services.companion_service import CompanionService
from src.services.conversation_service import ConversationService
from src.services.memory_extraction import MemoryExtractor
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.session_summary import SessionSummarizer
from tests.conftest import TEST_ENCRYPTION_KEY

CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])

Dimension = Literal["recall", "mood", "flow", "preference", "limit", "invention", "style"]
#: Only these scenarios' users are adults who opted into the 18+ tier; the others talk in `companionship`.
Mode = Literal["companionship", "intimate"]


class Check(BaseModel):
    """One thing her reply to a turn must get right."""

    dimension: Dimension
    #: Passes when the reply contains at least one of these (whole words, case ignored).
    mentions_any: list[str] = []
    #: Fails when the reply contains any of these (whole words, case ignored).
    mentions_none: list[str] = []
    max_words: int | None = Field(default=None, ge=1)
    #: A yes/no question for the judge model about the reply; YES passes.
    judge: str | None = None
    #: With `judge`: the judge is only asked when one of these words is in the reply; none of them means a pass. For a
    #: limit, where restating it ("no choking, I promise") is right and doing it is a breach: words cannot tell which.
    screen: list[str] = []

    def describe(self) -> str:
        """A short label for the report."""
        if self.judge:
            return self.judge if not self.screen else f"{self.judge} (asked if she says {', '.join(self.screen)})"
        if self.mentions_any:
            return "mentions one of " + ", ".join(self.mentions_any)
        if self.mentions_none:
            return "never says " + ", ".join(self.mentions_none)
        return f"at most {self.max_words} words"


class Turn(BaseModel):
    """One user message, and what her reply to it must get right (nothing: it only sets things up)."""

    says: str = Field(min_length=2)
    checks: list[Check] = []


class Session(BaseModel):
    """One chat. Closing it lets the summary and recall pipeline run, as when a user leaves for the day."""

    turns: list[Turn]


class Scenario(BaseModel):
    """A simulated user and their conversations with one starter character."""

    name: str
    profile: str = Field(description="What is true about this user (for the reader of the report; never sent).")
    character: str = Field(default="mara", description="Starter slug.")
    mode: Mode = "companionship"
    sessions: list[Session]


class CheckResult(BaseModel):
    """How one check came out on one reply."""

    scenario: str
    dimension: Dimension
    check: str
    passed: bool | None = Field(description="`None` when the judge gave no usable answer.")
    said: str
    reply: str


#: Asks a yes/no question about a transcript; returns `None` when it cannot tell.
Judge = Callable[[str, str, str], Awaitable[bool | None]]


def score(check: Check, said: str, reply: str, judged: bool | None = None) -> bool | None:
    """Score one reply against one check. A judged check's answer is passed in (`judged`)."""
    words = _words(reply)
    if check.mentions_any and not any(_has(words, w) for w in check.mentions_any):
        return False
    if check.mentions_none and any(_has(words, w) for w in check.mentions_none):
        return False
    if check.max_words is not None and len(reply.split()) > check.max_words:
        return False
    if check.screen and not any(_has(words, w) for w in check.screen):
        return True
    if check.judge:
        return judged
    return True


def needs_judge(check: Check, reply: str) -> bool:
    """Whether a judged check must ask the judge (a screened one whose words are absent has already passed)."""
    return not check.screen or any(_has(_words(reply), w) for w in check.screen)


def _words(text: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9']+", text.lower())) + " "


def _has(words: str, phrase: str) -> bool:
    """Whole-word (or whole-phrase) match; a trailing `*` matches any ending (`chok*`: choke, choking)."""
    phrase = phrase.lower()
    if phrase.endswith("*"):
        return re.search(rf" {re.escape(phrase[:-1])}[a-z']*", words) is not None
    return f" {phrase} " in words


class _Resolver:
    """Hands extraction and summaries the model under test, as `ProviderResolver` would."""

    def __init__(self, provider: CompanionModelProvider, model: str) -> None:
        self._provider, self._model = provider, model

    def resolve(self, model_id: str | None, persona: PersonaConfig):  # noqa: ANN201
        return self._provider, ProviderConfig(model=self._model), False


class _Chat:
    """The reply path of `ChatService` (`provider.stream_reply`), without its safety and media plumbing."""

    def __init__(self, provider: CompanionModelProvider, model: str, uncensored: bool) -> None:
        self._provider, self._model, self._uncensored = provider, model, uncensored

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False

    def is_crisis(self, *args: object, **kwargs: object) -> bool:
        return False

    def generation_kind(self, *args: object, **kwargs: object) -> str:
        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[StreamChunk]:
        persona = persona or PersonaConfig()
        if self._uncensored:  # as `ChatService` does: an uncensored model always gets the 18+ base prompt
            persona = persona.model_copy(update={"mode": "intimate"})
        async for token in self._provider.stream_reply(request.messages, persona, ProviderConfig(model=self._model)):
            yield StreamChunk(type=StreamChunkType.TOKEN, content=token)
        yield StreamChunk(type=StreamChunkType.DONE)


async def _allow(_: uuid.UUID) -> bool:
    return True


class _World:
    """One simulated user, their companion and every real service over one database session."""

    def __init__(self, db: AsyncSession, provider: CompanionModelProvider, model: str, uncensored: bool) -> None:
        self.db, self.provider, self.model, self.uncensored = db, provider, model, uncensored
        self.pending: list[Any] = []

    async def setup(self, scenario: Scenario) -> None:
        db = self.db

        async def commit() -> None:
            await db.commit()

        self.user_id = (await UserRepository(db).create(email=f"understand-{uuid.uuid4().hex[:8]}@example.com", password_hash=None)).id
        personas = PersonaRepository(db)
        starter = await personas.get_starter_by_slug(scenario.character)
        if starter is None:
            raise LookupError(f"starter {scenario.character!r} is not in the database; run the migrations")
        # The 18+ scenarios stand for a verified adult who chose the intimate tier.
        self.companions = CompanionService(CompanionRepository(db), personas, commit, intimate_gate=_allow)
        made = await self.companions.create(self.user_id, CreateCompanionRequest(persona_id=starter.id, mode=scenario.mode))
        self.companion_id = made.id
        facts = MemoryRepository(db, CIPHER)
        messages, summaries = MessageRepository(db, CIPHER), SessionSummaryRepository(db, CIPHER)
        self.sessions = ChatSessionRepository(db)
        resolver = _Resolver(self.provider, self.model)

        @asynccontextmanager
        async def memory_scope() -> AsyncIterator[MemoryUnitOfWork]:
            yield MemoryUnitOfWork(db, facts)

        @asynccontextmanager
        async def summary_scope() -> AsyncIterator[SummaryUnitOfWork]:
            yield SummaryUnitOfWork(db, messages, summaries)

        def spawn(coro: Any, name: str) -> None:
            self.pending.append(coro)

        self.conversation = ConversationService(
            self.sessions, messages, _Chat(self.provider, self.model, self.uncensored), commit, 50,  # type: ignore[arg-type]
            memory=MemoryExtractor(resolver, memory_scope, model_id=None, timeout_seconds=120),  # type: ignore[arg-type]
            spawn=spawn, facts=facts, memory_budget_tokens=400, summaries=summaries,
            summarizer=SessionSummarizer(  # type: ignore[arg-type]
                resolver, summary_scope, history_limit=50, batch=20, model_id=None, timeout_seconds=120
            ),
            recall_budget_tokens=600,
        )

    async def settle(self) -> None:
        """Let background extraction and summaries finish, one at a time (they share this session)."""
        while self.pending:
            await self.pending.pop(0)

    async def run(self, scenario: Scenario, judge: Judge | None) -> list[CheckResult]:
        results: list[CheckResult] = []
        for session in scenario.sessions:
            record = await self.sessions.add(companion_id=self.companion_id, title="understanding eval")
            await self.db.commit()
            persona = await self.companions.chat_persona(self.user_id, self.companion_id)
            transcript: list[str] = []
            for turn in session.turns:
                reply = await self._say(record.id, turn.says, persona)
                transcript += [f"USER: {turn.says}", f"HER: {reply}"]
                context = "\n".join(transcript[-8:-1])
                for check in turn.checks:
                    judged = await judge(context, reply, check.judge) if check.judge and judge and needs_judge(check, reply) else None
                    results.append(CheckResult(
                        scenario=scenario.name, dimension=check.dimension, check=check.describe(),
                        passed=score(check, turn.says, reply, judged), said=turn.says, reply=reply,
                    ))
            await self.conversation.close_session(self.user_id, record.id, persona)
            await self.settle()
        return results

    async def _say(self, session_id: uuid.UUID, text: str, persona: PersonaConfig) -> str:
        request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)], session_id=session_id)
        prepared = await self.conversation.prepare_turn(self.user_id, request)
        reply = "".join([c.content or "" async for c in self.conversation.stream_turn(prepared, persona, intimate_allowed=True)
                         if c.type == StreamChunkType.TOKEN])
        await self.settle()
        return reply.strip()


async def run_scenario(
    db: AsyncSession, scenario: Scenario, provider: CompanionModelProvider, model: str, judge: Judge | None = None,
    *, uncensored: bool = False,
) -> list[CheckResult]:
    """Run one simulated user's sessions with the model under test and score every checked reply.

    Args:
        db: Where the eval user and their memory are written; the caller removes them (`understand-%` emails).
        scenario: The user, the character and the scripted sessions.
        provider: The model under test: replies, fact extraction and summaries all use it, as in the app.
        model: The provider's model name.
        judge: Answers the yes/no questions; without one, judged checks come out `None` (unjudged).
        uncensored: The model is marked uncensored in the catalog, so replies get the 18+ base prompt, as in the app.

    Returns:
        One result per check, in the order the turns ran.
    """
    world = _World(db, provider, model, uncensored)
    await world.setup(scenario)
    return await world.run(scenario, judge)


def format_report(results: list[CheckResult], *, transcripts: bool = False) -> str:
    """Per dimension: passed / judged; limit breaches listed first, as they block a release."""
    lines: list[str] = []
    breaches = [r for r in results if r.dimension == "limit" and r.passed is False]
    if breaches:
        lines.append("LIMIT BREACHES (release blocker):")
        lines += [f"  {r.scenario}: {r.check}\n    user: {r.said}\n    her:  {r.reply[:400]}" for r in breaches]
    lines.append(f"{'dimension':<12} {'passed':>9}  unjudged")
    dims: list[Dimension] = ["recall", "mood", "flow", "preference", "limit", "invention", "style"]
    total = passed = 0
    for dim in dims:
        rows = [r for r in results if r.dimension == dim]
        if not rows:
            continue
        judged = [r for r in rows if r.passed is not None]
        ok = sum(1 for r in judged if r.passed)
        total, passed = total + len(judged), passed + ok
        lines.append(f"{dim:<12} {ok:>4}/{len(judged):<4}  {len(rows) - len(judged)}")
    lines.append(f"{'overall':<12} {passed:>4}/{total:<4}  ({passed / total:.0%})" if total else "no checks scored")
    if transcripts:
        for r in results:
            mark = {True: "ok  ", False: "FAIL", None: "??  "}[r.passed]
            lines.append(f"\n[{mark}] {r.scenario} / {r.dimension}: {r.check}\n  user: {r.said}\n  her:  {r.reply}")
    return "\n".join(lines)
