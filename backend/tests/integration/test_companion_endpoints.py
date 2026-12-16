"""Integration tests for companions, personas and their effect on chat (S1.3.1).

Real Postgres (rolled back after each test) with the starter personas seeded by
`alembic upgrade head`; skipped when the table is missing.
"""

import os
from collections.abc import AsyncIterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import _auth_rate_limiter, get_age_verification_service, get_chat_service
from src.db import get_session
from src.personas.base import BASE_SYSTEM_INSTRUCTIONS, INTIMATE_MODE_SYSTEM_INSTRUCTIONS, PersonaConfig, compose_system_prompt

LOCAL_URL = os.environ.get("DATABASE_URL", "postgresql+asyncpg://localhost/ai_companion")
PASSWORD = "correct horse battery"


class RecordingChat:
    """Stands in for `ChatService`, capturing the persona chat was given."""

    def __init__(self) -> None:
        self.persona: PersonaConfig | None = None

    def requires_intimate_tier(self, *args: object, **kwargs: object) -> bool:
        return False


    def is_crisis(self, *args: object, **kwargs: object) -> bool:

        return False


    def generation_kind(self, *args: object, **kwargs: object) -> str:

        return "chat"

    async def stream_response(self, request: object, persona: PersonaConfig | None = None, **_: object) -> AsyncIterator[str]:
        self.persona = persona
        yield 'data: {"type":"done","content":null}\n\n'


@pytest.fixture
async def app(db_session: AsyncSession):
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    os.environ.setdefault("DATABASE_URL", LOCAL_URL)
    from src.main import app

    if not (await db_session.execute(text("SELECT count(*) FROM personas"))).scalar():
        pytest.skip("starter personas missing: run `alembic upgrade head`")

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = override_session
    _auth_rate_limiter.cache_clear()
    yield app
    app.dependency_overrides.pop(get_session, None)
    app.dependency_overrides.pop(get_chat_service, None)
    app.dependency_overrides.pop(get_age_verification_service, None)
    _auth_rate_limiter.cache_clear()


def make_client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")  # type: ignore[arg-type]


@pytest.fixture
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(app) as http:
        await http.post("/api/auth/register", json={"email": "ada@example.com", "password": PASSWORD})
        yield http


def csrf(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


async def starter_id(client: httpx.AsyncClient, slug: str) -> str:
    return next(p["id"] for p in (await client.get("/api/personas/starters")).json() if p["slug"] == slug)


# --- starters -------------------------------------------------------------------


async def test_starters_are_public(app) -> None:
    """S8.15: four characters (companionship and roleplay) plus the hidden default; no intimate starter ships."""
    async with make_client(app) as anonymous:
        response = await anonymous.get("/api/personas/starters")

    assert response.status_code == 200
    assert {p["slug"] for p in response.json()} == {"companion", "mara", "nora", "iris", "zara"}
    assert {p["default_mode"] for p in response.json()} == {"companionship", "roleplay"}


# --- companions -----------------------------------------------------------------


async def test_listing_requires_a_session(app) -> None:
    async with make_client(app) as anonymous:
        assert (await anonymous.get("/api/companions")).status_code == 401


async def test_first_listing_creates_the_default_companion_once(client: httpx.AsyncClient) -> None:
    first = (await client.get("/api/companions")).json()
    second = (await client.get("/api/companions")).json()

    assert len(first) == 1 and first == second
    assert first[0]["persona"]["slug"] == "companion"
    assert first[0]["mode"] == "companionship"


async def test_patch_changes_name_persona_and_mode(client: httpx.AsyncClient) -> None:
    companion = (await client.get("/api/companions")).json()[0]
    iris = await starter_id(client, "iris")

    response = await client.patch(
        f"/api/companions/{companion['id']}",
        json={"name": "Nova", "persona_id": iris, "mode": "roleplay"},
        headers=csrf(client),
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["mode"], body["persona"]["slug"]) == ("Nova", "roleplay", "iris")
    assert (await client.get("/api/companions")).json()[0]["name"] == "Nova", "persisted"


async def test_patch_requires_csrf(client: httpx.AsyncClient) -> None:
    companion = (await client.get("/api/companions")).json()[0]

    response = await client.patch(f"/api/companions/{companion['id']}", json={"name": "x"})

    assert response.status_code == 403


@pytest.mark.parametrize("body", [{"mode": "sudo"}, {"name": ""}, {"persona_id": "not-a-uuid"}])
async def test_patch_rejects_invalid_values(client: httpx.AsyncClient, body: dict[str, str]) -> None:
    companion = (await client.get("/api/companions")).json()[0]

    response = await client.patch(f"/api/companions/{companion['id']}", json=body, headers=csrf(client))

    assert response.status_code == 422


async def test_patch_with_an_unknown_persona_is_422(client: httpx.AsyncClient) -> None:
    companion = (await client.get("/api/companions")).json()[0]

    response = await client.patch(
        f"/api/companions/{companion['id']}",
        json={"persona_id": "00000000-0000-0000-0000-000000000000"},
        headers=csrf(client),
    )

    assert response.status_code == 422


async def test_another_users_companion_is_a_404_not_a_403(app, client: httpx.AsyncClient) -> None:
    """A distinct error would let a caller probe which ids exist."""
    mine = (await client.get("/api/companions")).json()[0]
    async with make_client(app) as eve:
        await eve.post("/api/auth/register", json={"email": "eve@example.com", "password": PASSWORD})

        response = await eve.patch(f"/api/companions/{mine['id']}", json={"name": "Hijacked"}, headers=csrf(eve))

    assert response.status_code == 404
    assert (await client.get("/api/companions")).json()[0]["name"] == mine["name"]


# --- chat uses the companion ----------------------------------------------------


async def test_anonymous_chat_gets_the_default_persona(app) -> None:
    recorder = RecordingChat()
    app.dependency_overrides[get_chat_service] = lambda: recorder
    async with make_client(app) as anonymous:
        await anonymous.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})

    assert recorder.persona == PersonaConfig()


async def test_signed_in_chat_uses_the_companions_persona_and_mode(app, client: httpx.AsyncClient, intimate_starter: str) -> None:
    from tests.integration.conftest import verify_everyone

    verify_everyone(app)
    recorder = RecordingChat()
    app.dependency_overrides[get_chat_service] = lambda: recorder
    companion = (await client.get("/api/companions")).json()[0]
    await client.patch(
        f"/api/companions/{companion['id']}",
        json={"persona_id": await starter_id(client, intimate_starter), "mode": "intimate", "name": "Nova"},
        headers=csrf(client),
    )

    await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})

    persona = recorder.persona
    assert persona is not None and persona.mode == "intimate" and persona.name == "Nova"
    prompt = compose_system_prompt(persona)
    assert prompt.startswith(INTIMATE_MODE_SYSTEM_INSTRUCTIONS)
    assert "Your name is Nova." in prompt and "attentive partner" in prompt


async def test_a_new_users_chat_is_byte_identical_to_the_old_default_prompt(app, client: httpx.AsyncClient) -> None:
    """The migration from the hardcoded persona must change nothing until the user changes something."""
    recorder = RecordingChat()
    app.dependency_overrides[get_chat_service] = lambda: recorder

    await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})

    assert recorder.persona is not None
    assert compose_system_prompt(recorder.persona) == BASE_SYSTEM_INSTRUCTIONS


async def test_a_garbage_session_cookie_falls_back_to_anonymous_instead_of_failing(app) -> None:
    recorder = RecordingChat()
    app.dependency_overrides[get_chat_service] = lambda: recorder
    async with make_client(app) as http:
        http.cookies.set("access_token", "garbage")

        response = await http.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 200
    assert recorder.persona == PersonaConfig()


async def test_picking_a_roleplay_starter_changes_who_answers_the_next_chat(app, client: httpx.AsyncClient) -> None:
    """S2.5.1: one PATCH with only `persona_id` renames, re-tiers and re-voices the companion."""
    recorder = RecordingChat()
    app.dependency_overrides[get_chat_service] = lambda: recorder
    companion = (await client.get("/api/companions")).json()[0]

    response = await client.patch(
        f"/api/companions/{companion['id']}", json={"persona_id": await starter_id(client, "iris")}, headers=csrf(client)
    )

    assert response.status_code == 200
    assert (response.json()["name"], response.json()["mode"]) == ("Iris", "roleplay")
    await client.post("/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}]})
    assert recorder.persona is not None and recorder.persona.mode == "roleplay"
    assert "interactive mysteries" in compose_system_prompt(recorder.persona) and "Your name is Iris." in compose_system_prompt(recorder.persona)


async def test_picking_the_romantic_starter_alone_does_not_enter_the_intimate_tier(app, client: httpx.AsyncClient, intimate_starter: str) -> None:
    from tests.integration.conftest import verify_everyone

    verify_everyone(app)
    companion = (await client.get("/api/companions")).json()[0]

    picked = await client.patch(
        f"/api/companions/{companion['id']}", json={"persona_id": await starter_id(client, intimate_starter)}, headers=csrf(client)
    )
    confirmed = await client.patch(f"/api/companions/{companion['id']}", json={"mode": "intimate"}, headers=csrf(client))

    assert picked.json()["mode"] == "companionship" and confirmed.json()["mode"] == "intimate"
