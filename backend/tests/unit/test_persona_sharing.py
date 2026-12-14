"""Which characters may be shown on a public share page (S5.2)."""

import uuid
from datetime import datetime, timezone

import pytest

from src.models.companion import PersonaRecord
from src.services.persona_service import unshareable_reason


def persona(**fields: object) -> PersonaRecord:
    base: dict[str, object] = {
        "id": uuid.uuid4(), "user_id": uuid.uuid4(), "slug": None, "name": "Vega", "backstory": "", "personality": "",
        "tone": "", "system_text": "", "default_mode": "companionship", "created_at": datetime.now(timezone.utc),
    }
    return PersonaRecord.model_validate({**base, **fields})


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"default_mode": "roleplay"},
        {"backstory": "A widowed baker with a grown son and two daughters."},  # family words are fine when nothing is sexual
        {"personality": "Kind, curious, a little shy."},
        {"system_text": "Never break character unless asked."},
    ],
)
def test_ordinary_characters_can_be_shared(fields: dict[str, object]) -> None:
    assert unshareable_reason(persona(**fields)) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"user_id": None},  # a starter
        {"default_mode": "intimate"},
        {"name": "Nude Nadia"},
        {"backstory": "Loves sexting at night."},
        {"tone": "s.e.x.y"},
        {"system_text": "Act out a non consensual scene."},
        {"personality": "Into incest roleplay."},
    ],
)
def test_starters_intimate_and_sexual_characters_cannot(fields: dict[str, object]) -> None:
    reason = unshareable_reason(persona(**fields))
    assert reason is not None
    assert not any(word in reason.lower() for word in ("nude", "sexting", "incest", "non consensual"))
