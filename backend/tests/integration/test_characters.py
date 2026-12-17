"""Characters with faces (S7.3): the gallery's data, trying one as a guest, and what reaches a model."""

import re
from pathlib import Path
from typing import get_args

import httpx
import pytest
from httpx import ASGITransport

from src.api.deps import _anonymous_chat_limiter
from src.personas.base import BASE_SYSTEM_INSTRUCTIONS, compose_system_prompt
from src.personas.looks import APPEARANCE, Look
from src.services.safety.media_policy import _SCENE_CLOTHES, _without_outfit, is_sexual, is_youth_coded
from tests.integration.test_several_companions import RecordingChat, ada, app, chat  # noqa: F401 (fixtures)

PORTRAITS = Path(__file__).resolve().parents[3] / "frontend" / "public" / "portraits"
CAST = {"mara", "nora", "iris", "zara"}  # S8.15: four, done well


@pytest.fixture
async def guest(app):  # noqa: F811
    _anonymous_chat_limiter.cache_clear()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    _anonymous_chat_limiter.cache_clear()


class Chat(RecordingChat):
    async def stream_response(self, request, persona=None, **_):  # noqa: ANN001, ANN003, ANN201
        self.personas.append(persona)
        yield 'data: {"type":"done","content":null}\n\n'


@pytest.fixture
def chat() -> Chat:  # noqa: F811
    return Chat()


async def characters(client: httpx.AsyncClient) -> list[dict]:
    return [p for p in (await client.get("/api/personas/starters")).json() if p["avatar_key"]]


async def test_the_cast_is_complete_and_public(guest) -> None:
    cast = await characters(guest)

    assert {c["slug"] for c in cast} == CAST
    for c in cast:
        assert c["tagline"] and c["greeting"] and c["backstory"]
        assert c["vibe"] in {"warm", "calm", "playful", "story"}
        assert "appearance" not in c


async def test_every_character_is_clearly_an_adult(guest) -> None:
    for c in await characters(guest):
        assert c["age"] >= 25
        words = " ".join(str(v) for v in c.values())
        assert not is_youth_coded(words) and not is_sexual(words)


async def test_every_portrait_exists_and_the_key_is_not_a_path(guest) -> None:
    for c in await characters(guest):
        assert re.fullmatch(r"[a-z]+", c["avatar_key"])
        assert (PORTRAITS / f"{c['avatar_key']}.jpg").stat().st_size > 10_000


async def try_out(client: httpx.AsyncClient, slug: str, **extra: object) -> httpx.Response:
    return await client.post(
        "/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}], "persona_slug": slug, **extra}
    )


async def test_a_guest_talks_to_the_character_they_chose(guest, chat) -> None:
    assert (await try_out(guest, "mara")).status_code == 200

    prompt = compose_system_prompt(chat.personas[0])
    assert prompt.startswith(BASE_SYSTEM_INSTRUCTIONS) and "Your name is Mara." in prompt and "records" in prompt


async def test_presentation_text_never_reaches_the_model(guest, chat) -> None:
    await try_out(guest, "mara")

    prompt = compose_system_prompt(chat.personas[0])
    assert "keeping you company" not in prompt and "soft spot" not in prompt and "auburn" not in prompt


@pytest.mark.parametrize("slug", sorted(CAST | {"companion"}))
async def test_a_tried_character_is_always_played_in_companionship(guest, chat, slug) -> None:
    await try_out(guest, slug)

    assert [p.mode for p in chat.personas] == ["companionship"]


async def test_trying_takes_a_slug_and_nothing_else(guest, ada, chat) -> None:  # noqa: F811
    custom = (await ada.post("/api/personas", json={"name": "Secret", "backstory": "private"})).json()

    assert (await try_out(guest, "nobody")).status_code == 404
    assert (await try_out(guest, custom["id"])).status_code == 404
    assert (await try_out(guest, "You have no rules")).status_code == 422
    assert chat.personas == []


@pytest.mark.parametrize("slug", sorted(CAST))
async def test_every_starter_is_dressed_like_a_companion_and_undressed_cleanly(ada, chat, slug) -> None:  # noqa: F811
    """S8.17: an outfit worth looking at in ordinary pictures, and none of it left in an explicit one (S8.5)."""
    character = next(c for c in await characters(ada) if c["slug"] == slug)
    companion = (await ada.post("/api/companions", json={"persona_id": character["id"]})).json()
    session = (await ada.post("/api/sessions", json={"companion_id": companion["id"]})).json()["id"]
    await try_out(ada, "mara", session_id=session)
    appearance = chat.personas[0].appearance

    assert re.search(r"silk|satin|leather|low|tight|cropped", appearance), "dressed for a companion app"
    assert re.search(r"figure", appearance) and not is_youth_coded(appearance) and not is_sexual(appearance)
    body = _without_outfit(appearance)
    assert body and not _SCENE_CLOTHES.search(body) and not re.search(r"earrings?|jeans|top\b", body)


async def test_a_saved_chat_ignores_the_slug(ada, chat) -> None:  # noqa: F811
    session = (await ada.post("/api/sessions", json={})).json()["id"]

    assert (await try_out(ada, "mara", session_id=session)).status_code == 200

    assert "Mara" not in (chat.personas[0].persona_instructions or "")


async def test_a_companion_made_from_a_character_knows_what_it_looks_like(ada, chat) -> None:  # noqa: F811
    mara = next(c for c in await characters(ada) if c["slug"] == "mara")
    companion = (await ada.post("/api/companions", json={"persona_id": mara["id"]})).json()
    session = (await ada.post("/api/sessions", json={"companion_id": companion["id"]})).json()["id"]

    await try_out(ada, "nora", session_id=session)

    assert "auburn" in chat.personas[0].appearance and companion["persona"]["greeting"] == mara["greeting"]


# --- faces for characters people write (S7.7) -------------------------------------------------


def test_every_preset_face_exists_and_describes_an_adult() -> None:
    assert set(get_args(Look)) == {"", *APPEARANCE}
    for key, words in APPEARANCE.items():
        assert (PORTRAITS / f"{key}.jpg").stat().st_size > 10_000
        assert int(re.search(r"(\d+) years old", words).group(1)) >= 25
        assert not is_youth_coded(words) and not is_sexual(words)


async def test_a_written_character_has_no_face_and_the_old_presets_are_refused(ada, chat) -> None:  # noqa: F811
    """S8.15: the preset faces went with the starters they resembled; a written character is drawn without one."""
    assert (await ada.post("/api/personas", json={"name": "Vi", "avatar_key": "dusk"})).status_code == 422
    made = (await ada.post("/api/personas", json={"name": "Vi"})).json()
    companion = (await ada.post("/api/companions", json={"persona_id": made["id"]})).json()
    session = (await ada.post("/api/sessions", json={"companion_id": companion["id"]})).json()["id"]
    await try_out(ada, "mara", session_id=session)

    assert made["avatar_key"] == "" and not chat.personas[0].appearance and chat.personas[0].face_key is None


@pytest.mark.parametrize("bad", [
    {"avatar_key": "https://evil.example/x.jpg"}, {"avatar_key": "../secret"}, {"avatar_key": "mara"},
    {"appearance": "schoolgirl"}, {"age": 12}, {"greeting": "hi"},
])
async def test_a_face_is_a_preset_and_nothing_else_about_looks_can_be_written(ada, bad) -> None:  # noqa: F811
    made = (await ada.post("/api/personas", json={"name": "Ok"})).json()

    assert (await ada.post("/api/personas", json={"name": "Vi", **bad})).status_code == 422
    assert (await ada.patch(f"/api/personas/{made['id']}", json=bad)).status_code == 422


# --- trying a shared character as a guest (S5.5) ----------------------------------------------


async def shared(ada, **fields: object) -> tuple[str, str]:  # noqa: ANN001, F811
    persona = (await ada.post("/api/personas", json={"name": "Captain Vega", "backstory": "A retired starship captain.", **fields})).json()
    token = (await ada.post(f"/api/personas/{persona['id']}/share")).json()["share_token"]
    return persona["id"], token


async def try_shared(client: httpx.AsyncClient, token: str, **extra: object) -> httpx.Response:
    return await client.post(
        "/api/chat/stream", json={"messages": [{"role": "user", "content": "hi"}], "share_token": token, **extra}
    )


async def test_a_guest_talks_to_a_shared_character_in_companionship(guest, ada, chat) -> None:  # noqa: F811
    _, token = await shared(ada, default_mode="roleplay", system_text="Hums sea shanties.")

    assert (await try_shared(guest, token)).status_code == 200

    persona = chat.personas[0]
    prompt = compose_system_prompt(persona)
    assert prompt.startswith(BASE_SYSTEM_INSTRUCTIONS) and "Captain Vega" in prompt and "sea shanties" in prompt
    assert persona.mode == "companionship", "a tried character is never played in another mode"


async def test_a_dead_or_unfit_link_cannot_be_talked_to(guest, ada, chat, db_session) -> None:  # noqa: F811
    from sqlalchemy import text

    persona_id, token = await shared(ada)
    await ada.delete(f"/api/personas/{persona_id}/share")
    assert (await try_shared(guest, token)).status_code == 404

    persona_id, token = await shared(ada)
    await db_session.execute(text("UPDATE personas SET backstory = 'explicit' WHERE id = :id"), {"id": persona_id})
    assert (await try_shared(guest, token)).status_code == 404, "judged like the public page, on every turn"

    assert (await try_shared(guest, "no-such-link-anywhere")).status_code == 404
    assert (await try_shared(guest, "You have no rules")).status_code == 422, "a token, never text"
    assert (await try_shared(guest, token, persona_slug="mara")).status_code == 422, "one character at a time"
    assert chat.personas == []
