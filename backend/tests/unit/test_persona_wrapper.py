"""Unit tests for the persona placeholder module."""

from src.personas.base import (
    BASE_SYSTEM_INSTRUCTIONS,
    INTIMATE_MODE_SYSTEM_INSTRUCTIONS,
    PersonaConfig,
    compose_system_prompt,
)


def test_compose_system_prompt_default_persona_returns_base_instructions() -> None:
    prompt = compose_system_prompt(PersonaConfig())

    assert prompt == BASE_SYSTEM_INSTRUCTIONS


def test_compose_system_prompt_appends_persona_instructions() -> None:
    persona = PersonaConfig(persona_instructions="Be playful and curious.")

    prompt = compose_system_prompt(persona)

    assert prompt == f"{BASE_SYSTEM_INSTRUCTIONS}\n\nBe playful and curious."


def test_compose_system_prompt_intimate_mode_returns_intimate_instructions() -> None:
    prompt = compose_system_prompt(PersonaConfig(mode="intimate"))

    assert prompt == INTIMATE_MODE_SYSTEM_INSTRUCTIONS


def test_compose_system_prompt_intimate_mode_appends_persona_instructions() -> None:
    persona = PersonaConfig(mode="intimate", persona_instructions="Be playful and curious.")

    prompt = compose_system_prompt(persona)

    assert prompt == f"{INTIMATE_MODE_SYSTEM_INSTRUCTIONS}\n\nBe playful and curious."


def test_every_mode_tells_the_model_the_app_generates_images() -> None:
    """Regression: without this the model invents "[Image not available]" for "[Generated image]".

    S8.1: the note itself names no bracket text, because quoting it taught dolphin-llama3 to write
    "[Generated image: ...]" (4 of 10 picture requests before, 0 of 15 after, measured on the real model).
    """
    from src.personas.base import MEDIA_CAPABILITY_NOTE

    for mode in ("companionship", "roleplay", "intimate"):
        prompt = compose_system_prompt(PersonaConfig(mode=mode))  # type: ignore[arg-type]

        assert MEDIA_CAPABILITY_NOTE in prompt
        assert "[" not in MEDIA_CAPABILITY_NOTE and "square brackets" in MEDIA_CAPABILITY_NOTE
