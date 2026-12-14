"""Several companions per user (S7.2) on real Postgres.

The acceptance criterion: persona, mode and memory all come from the chat's own companion, and never cross.
"""

import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import (
    _auth_rate_limiter,
    get_age_verification_service,
    get_chat_service,
    get_conversation_service,
    get_entitlements,
    get_memory_extractor,
    get_session_summarizer,
)
from src.config import Settings
from src.db import get_session
from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.personas.base import PersonaConfig
from src.repositories.encryption import FernetCipher
from src.repositories.memory_repository import MemoryRepository
from src.services.companion_service import MAX_COMPANIONS
from tests.conftest import TEST_ENCRYPTION_KEY
from tests.integration.conftest import verify_everyone

PASSWORD = "correct horse battery"
CIPHER = FernetCipher([TEST_ENCRYPTION_KEY])


class RecordingChat:
    """Stands in for `ChatService`; keeps the persona each turn ran under and what the gates were asked about."""

    def __init__(self) -> None:
        self.personas: list[PersonaConfig] = []
        self.gated: list[str] = []
        self.crisis = False

    def requires_intimate_tier(self, request: ChatRequest, persona: PersonaConfig) -> bool:
        self.gated.append(persona.mode)
        return persona.mode == "intimate"

    def is_crisis(self, request: ChatRequest) -> bool:
        return self.crisis

    def generation_kind(self, request: ChatRequest) -> str:
        return "chat"

    async def stream_chunks(self, request: ChatRequest, persona: PersonaConfig, **_: object) -> AsyncIterator[StreamChunk]:
        self.personas.append(persona)
        yield StreamChunk(type=StreamChunkType.TOKEN, content="ok")
        yield StreamChunk(type=StreamChunkType.DONE)


@pytest.fixture
def chat() -> RecordingChat:
    return RecordingChat()


@pytest.fixture
async def app(db_session: AsyncSession, chat: RecordingChat):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    overridden = {
        get_session: override_session,
        get_chat_service: lambda: chat,
        get_memory_extractor: lambda: None,
        get_session_summarizer: lambda: None,
    }
    app.dependency_overrides.update(overridden)
    _auth_rate_limiter.cache_clear()
    yield app
    for dep in (*overridden, get_age_verification_service, get_entitlements, get_conversation_service):
        app.dependency_overrides.pop(dep, None)
    _auth_rate_limiter.cache_clear()


async def signed_in(app, email: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = client.cookies.get("csrf_token") or ""
    return client


@pytest.fixture
async def ada(app) -> AsyncIterator[httpx.AsyncClient]:
    client = await signed_in(app, "ada@example.com")
    yield client
    await client.aclose()


@pytest.fixture
async def bob(app) -> AsyncIterator[httpx.AsyncClient]:
    client = await signed_in(app, "bob@example.com")
    yield client
    await client.aclose()


async def starter(client: httpx.AsyncClient, slug: str = "storyteller") -> str:
    return next(p["id"] for p in (await client.get("/api/personas/starters")).json() if p["slug"] == slug)


async def make(client: httpx.AsyncClient, slug: str = "storyteller", **body: object) -> httpx.Response:
    return await client.post("/api/companions", json={"persona_id": await starter(client, slug), **body})


async def chat_with(client: httpx.AsyncClient, companion_id: str) -> str:
    response = await client.post("/api/sessions", json={"companion_id": companion_id})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def say(client: httpx.AsyncClient, session_id: str, words: str = "hi") -> httpx.Response:
    return await client.post(
        "/api/chat/stream", json={"messages": [{"role": "user", "content": words}], "session_id": session_id}
    )


@pytest.fixture
async def pair(app, ada) -> tuple[str, str]:
    """Ada's first (companionship) and second (intimate) companion, with Ada verified."""
    verify_everyone(app)
    first = (await ada.get("/api/companions")).json()[0]["id"]
    second = await make(ada, "romantic-partner", name="Mara", mode="intimate")
    assert second.status_code == 201, second.text
    return first, second.json()["id"]


# --- persona and mode come from the chat's own companion ------------------------------


async def test_each_chat_is_played_by_its_own_companion(ada, pair, chat) -> None:
    plain, intimate = await chat_with(ada, pair[0]), await chat_with(ada, pair[1])

    for session in (plain, intimate, plain):
        assert (await say(ada, session)).status_code == 200

    assert [p.mode for p in chat.personas] == ["companionship", "intimate", "companionship"]
    assert "Your name is Mara." in (chat.personas[1].persona_instructions or "")
    assert "Mara" not in (chat.personas[0].persona_instructions or "")


async def test_the_gates_judge_the_chats_companion_not_the_first_one(ada, pair, chat) -> None:
    await say(ada, await chat_with(ada, pair[1]))

    assert set(chat.gated) == {"intimate"}


async def test_the_tier_gate_refuses_an_intimate_second_companion(app, ada, pair, chat) -> None:
    from src.services.billing.entitlements import UpgradeRequiredError

    class FreeTier:
        def permits(self, tier: str, feature: str) -> bool:
            return False

        def require(self, tier: str, feature: str) -> None:
            raise UpgradeRequiredError(feature, "intimate")

    session = await chat_with(ada, pair[1])
    app.dependency_overrides[get_entitlements] = lambda: FreeTier()

    refused = await say(ada, session)

    assert refused.status_code == 403 and refused.json()["detail"] == "upgrade_required"
    assert chat.personas == []
    chat.crisis = True
    assert (await say(ada, session)).status_code == 200, "a crisis disclosure is answered whatever the tier"


async def test_an_unverified_users_intimate_companion_is_played_as_companionship(app, ada, pair, chat) -> None:
    session = await chat_with(ada, pair[1])
    app.dependency_overrides.pop(get_age_verification_service)

    assert (await say(ada, session)).status_code == 200

    assert chat.personas[0].mode == "companionship"


async def test_closing_a_chat_uses_that_chats_companion(app, ada, pair) -> None:
    seen: list[PersonaConfig] = []

    class Conversation:
        async def close_session(self, user_id: object, session_id: object, persona: PersonaConfig, model_id: str | None) -> None:
            seen.append(persona)

    session = await chat_with(ada, pair[1])
    app.dependency_overrides[get_conversation_service] = lambda: Conversation()

    assert (await ada.post(f"/api/sessions/{session}/close")).status_code == 202

    assert seen[0].mode == "intimate"


# --- memory -----------------------------------------------------------------------------


async def test_what_one_companion_knows_never_reaches_the_other(ada, pair, chat, db_session) -> None:
    facts = MemoryRepository(db_session, CIPHER)
    for companion, value in zip(pair, ("Anna", "Rex")):
        await facts.add(companion_id=uuid.UUID(companion), category="other", key="name", value=value, confidence=0.9,
                        source_message_id=None)

    for companion in pair:
        await say(ada, await chat_with(ada, companion))

    blocks = [p.memory_block or "" for p in chat.personas]
    assert "Anna" in blocks[0] and "Rex" not in blocks[0]
    assert "Rex" in blocks[1] and "Anna" not in blocks[1]


async def test_memory_controls_touch_only_the_named_companion(ada, pair, db_session) -> None:
    facts = MemoryRepository(db_session, CIPHER)
    made = [
        await facts.add(companion_id=uuid.UUID(c), category="other", key="k", value=v, confidence=0.9, source_message_id=None)
        for c, v in zip(pair, ("one", "two"))
    ]
    where = [{"companion_id": c} for c in pair]

    for params, value in zip(where, ("one", "two")):
        assert [f["value"] for f in (await ada.get("/api/memory/facts", params=params)).json()] == [value]
    cross = f"/api/memory/facts/{made[0].id}"
    assert (await ada.patch(cross, params=where[1], json={"value": "x"})).status_code == 404
    assert (await ada.delete(cross, params=where[1])).status_code == 404
    assert (await ada.put("/api/memory/settings", params=where[1], json={"enabled": False})).status_code == 200
    assert (await ada.get("/api/memory/settings", params=where[0])).json()["enabled"] is True
    assert (await ada.post("/api/memory/reset", params=where[1], json={"confirm": True})).status_code == 200
    assert [f["value"] for f in (await ada.get("/api/memory/facts", params=where[0])).json()] == ["one"]
    assert (await ada.get("/api/memory/facts", params=where[1])).json() == []


# --- other people's ids -------------------------------------------------------------------


async def test_someone_elses_companion_is_a_404_everywhere(bob, ada, pair, chat) -> None:
    theirs = {"companion_id": pair[1]}
    session = await chat_with(ada, pair[1])

    responses = [
        await bob.delete(f"/api/companions/{pair[1]}"),
        await bob.post("/api/sessions", json=theirs),
        await bob.get("/api/memory/facts", params=theirs),
        await bob.patch(f"/api/memory/facts/{uuid.uuid4()}", params=theirs, json={"pinned": True}),
        await bob.delete(f"/api/memory/facts/{uuid.uuid4()}", params=theirs),
        await bob.post("/api/memory/reset", params=theirs, json={"confirm": True}),
        await bob.get("/api/memory/settings", params=theirs),
        await bob.put("/api/memory/settings", params=theirs, json={"enabled": False}),
        await say(bob, session),
        await bob.post(f"/api/sessions/{session}/close"),
        await ada.delete(f"/api/companions/{uuid.uuid4()}"),
    ]

    assert [r.status_code for r in responses] == [404] * len(responses)
    assert (await bob.get("/api/sessions", params=theirs)).json() == []
    assert chat.personas == []
    assert len((await ada.get("/api/companions")).json()) == 2


# --- creating and deleting ------------------------------------------------------------------


async def test_creating_takes_the_personas_name_and_mode_unless_told_otherwise(ada) -> None:
    default, named = (await make(ada)).json(), (await make(ada, name="  Iris  Vale ", mode="companionship")).json()

    assert (default["name"], default["mode"]) == ("Storyteller", "roleplay")
    assert (named["name"], named["mode"]) == ("Iris Vale", "companionship")


async def test_an_intimate_persona_never_enters_the_tier_by_itself(ada) -> None:
    assert (await make(ada, "romantic-partner")).json()["mode"] == "companionship"


async def test_the_intimate_mode_needs_a_verified_adult(ada) -> None:
    refused = await make(ada, "romantic-partner", mode="intimate")

    assert refused.status_code == 403 and refused.json()["detail"] == "age_verification_required"
    assert (await ada.get("/api/sessions")).json() == []


async def test_creating_rejects_bad_input(ada, bob) -> None:
    theirs = (await bob.post("/api/personas", json={"name": "Secret"})).json()["id"]

    assert (await ada.post("/api/companions", json={"persona_id": theirs})).status_code == 422
    assert (await ada.post("/api/companions", json={"persona_id": str(uuid.uuid4())})).status_code == 422
    assert (await make(ada, name="   ")).status_code == 422
    ada.headers.pop("X-CSRF-Token")
    assert (await make(ada)).status_code == 403


async def test_there_is_a_cap(ada) -> None:
    for _ in range(MAX_COMPANIONS):
        assert (await make(ada)).status_code == 201

    assert (await make(ada)).status_code == 409


async def test_the_oldest_companion_stays_the_default(ada, pair) -> None:
    assert [c["id"] for c in (await ada.get("/api/companions")).json()] == list(pair)
    assert (await ada.post("/api/sessions", json={})).json()["companion_id"] == pair[0]


async def test_sessions_can_be_listed_for_one_companion(ada, pair) -> None:
    sessions = [await chat_with(ada, c) for c in pair]

    for companion, session in zip(pair, sessions):
        listed = (await ada.get("/api/sessions", params={"companion_id": companion})).json()
        assert [s["id"] for s in listed] == [session]
    assert len((await ada.get("/api/sessions")).json()) == 2


async def test_deleting_takes_its_chats_and_memory_and_nothing_else(ada, pair, db_session) -> None:
    facts = MemoryRepository(db_session, CIPHER)
    for companion in pair:
        await facts.add(companion_id=uuid.UUID(companion), category="other", key="k", value="v", confidence=0.9,
                        source_message_id=None)
    kept, gone = [await chat_with(ada, c) for c in pair]
    await say(ada, gone)

    assert (await ada.delete(f"/api/companions/{pair[1]}")).status_code == 204

    async def count(sql: str, **params: object) -> int:
        return (await db_session.execute(text(sql), params)).scalar_one()

    assert await count("select count(*) from memory_facts where companion_id = :c", c=uuid.UUID(pair[1])) == 0
    assert await count("select count(*) from messages where session_id = :s", s=uuid.UUID(gone)) == 0
    assert await count("select count(*) from memory_facts where companion_id = :c", c=uuid.UUID(pair[0])) == 1
    assert [s["id"] for s in (await ada.get("/api/sessions")).json()] == [kept]


async def test_a_new_user_can_choose_who_they_meet_first(ada) -> None:
    only_existing = {"existing_only": "true"}
    assert (await ada.get("/api/companions", params=only_existing)).json() == []
    mara = await starter(ada, "mara")
    made = (await ada.post("/api/companions", json={"persona_id": mara})).json()
    await ada.post("/api/sessions", json={"companion_id": made["id"]})

    assert [c["name"] for c in (await ada.get("/api/companions", params=only_existing)).json()] == ["Mara"]
