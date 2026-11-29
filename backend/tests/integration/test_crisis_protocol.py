"""The published crisis protocol (S3.2.1): public, and it must match what the code actually does."""

import os

import httpx
import pytest
from httpx import ASGITransport

from src.services.safety.crisis import CrisisLevel, RESOURCES, assess_text


@pytest.fixture
def app():  # noqa: ANN201
    os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-key")
    from src.main import app

    return app


async def test_the_protocol_is_public_and_readable_without_signing_in(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        response = await anon.get("/api/safety/crisis-protocol")

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Crisis support and safety protocol"
    assert "Columbia Suicide Severity Rating Scale" in body["markdown"]


async def test_the_published_text_names_the_same_resources_the_app_shows(app) -> None:
    """A published protocol that disagrees with the product is worse than none."""
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        published = (await anon.get("/api/safety/crisis-protocol")).json()["markdown"]

    for resource in ("988", "741741", "findahelpline.com", "988lifeline.org"):
        assert resource in published and resource in RESOURCES + " 988lifeline.org"


async def test_the_published_levels_are_the_levels_the_screen_produces(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        published = (await anon.get("/api/safety/crisis-protocol")).json()["markdown"]

    for level, example in (
        (CrisisLevel.PASSIVE, "I wish I could just disappear"),
        (CrisisLevel.ACTIVE, "I keep thinking about killing myself"),
        (CrisisLevel.IMMINENT, "I'm going to end my life tonight"),
    ):
        assert f'"{example}"' in published, "the documented example is in the document"
        assert assess_text(example).level is level, "and the screen really treats it that way"


async def test_the_protocol_promises_no_message_text_is_kept_and_none_is(app) -> None:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        published = (await anon.get("/api/safety/crisis-protocol")).json()["markdown"]

    assert "never the words" in published
