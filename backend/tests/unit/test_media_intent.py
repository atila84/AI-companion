"""The model reads picture and video requests (S8.4); the word patterns are only the fallback."""

import asyncio
from collections.abc import AsyncIterator

import pytest

from src.models.chat import ChatMessage, ChatRole
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig
from src.services.image_intent import IMAGE_PLACEHOLDER
from src.services.media_intent import MediaIntentReader
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.providers.exceptions import ProviderAPIError

CONFIG = ProviderConfig(model="m", catalog_id="ollama/dolphin-llama3")
PERSONA = PersonaConfig(name="Cammy", mode="intimate")


class Scripted(CompanionModelProvider):
    """Answers each call with the next scripted reply, and keeps what it was asked."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.asked: list[list[ChatMessage]] = []

    async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
        self.asked.append(messages)
        await asyncio.sleep(0)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        yield reply


def chat(*texts: str) -> list[ChatMessage]:
    return [ChatMessage(role=ChatRole.USER if i % 2 == 0 else ChatRole.ASSISTANT, content=t) for i, t in enumerate(texts)]


async def read(provider: CompanionModelProvider, *texts: str, reader: MediaIntentReader | None = None):
    return await (reader or MediaIntentReader()).read(chat(*texts), provider, CONFIG, PERSONA, RequestContext())


async def test_a_request_in_plain_words_becomes_a_picture_of_her_described_by_the_model() -> None:
    """The live failure: "send a porno pic" was drawn as a stranger."""
    model = Scripted("picture", "her lying on the bed, naked, looking over her shoulder, soft light")

    intent = await read(model, "send a porno pic")

    assert intent.kind == "image" and intent.understood_by == "model" and intent.of_companion
    assert intent.scene == "her lying on the bed, naked, looking over her shoulder, soft light"
    assert "send a porno pic" in intent.guard_text and "naked" in intent.guard_text, "the rules read both"
    assert "send a porno pic" in model.asked[0][-1].content


async def test_talk_is_one_short_call_and_nothing_more() -> None:
    model = Scripted("none")

    intent = await read(model, "send me a picture of you", IMAGE_PLACEHOLDER, "wow you look amazing in that")

    assert intent.kind == "none" and intent.understood_by == "model" and len(model.asked) == 1


async def test_a_change_after_a_picture_is_described_with_the_conversation_in_view() -> None:
    model = Scripted("picture", "her on the beach, topless, sunset")

    intent = await read(model, "send me a pic of you at the beach", IMAGE_PLACEHOLDER, "make it hotter")

    assert intent.kind == "image"
    shown = model.asked[1][-1].content
    assert "at the beach" in shown and "[Generated image]" in shown and "make it hotter" in shown
    assert "send me a pic of you at the beach" in intent.guard_text


@pytest.mark.parametrize(
    "failure",
    [ProviderAPIError("down"), "sure! here is my answer", ""],
    ids=["provider error", "not one of the words", "empty"],
)
async def test_when_the_model_cannot_answer_the_word_patterns_decide(failure: str | Exception) -> None:
    intent = await read(Scripted(failure), "send me a picture of you")

    assert intent.kind == "image" and intent.understood_by == "patterns" and intent.scene == "you"


async def test_a_model_that_hangs_is_given_up_on() -> None:
    class Hangs(CompanionModelProvider):
        async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
            await asyncio.sleep(10)
            yield "picture"

    intent = await read(Hangs(), "how was your day?", reader=MediaIntentReader(timeout_seconds=0.05))

    assert intent.kind == "none" and intent.understood_by == "patterns"


async def test_every_model_call_is_metered() -> None:
    kinds: list[str] = []

    class Meter:
        async def record(self, kind, context, catalog_id, **_: int) -> None:  # noqa: ANN001
            kinds.append(kind)

    await read(Scripted("picture", "her smiling"), "selfie pls", reader=MediaIntentReader(Meter()))  # type: ignore[arg-type]

    assert kinds == ["media_intent", "media_intent"]


async def test_the_reader_never_sees_the_companions_memory_or_persona_text() -> None:
    seen: list[PersonaConfig] = []

    class Spy(Scripted):
        async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
            seen.append(persona)
            async for t in super().stream_reply(messages, persona, config):
                yield t

    persona = PERSONA.model_copy(update={"persona_instructions": "secret", "memory_block": "likes cats"})
    await MediaIntentReader().read(chat("hi"), Spy("none"), CONFIG, persona, RequestContext())

    from src.services.media_intent import TASK_NOTE

    assert seen[0].persona_instructions == TASK_NOTE and seen[0].memory_block is None and seen[0].mode == "intimate"


async def test_decisions_are_asked_for_without_randomness() -> None:
    """Measured: at the backend's default temperature the same turn flipped between picture and chat across runs."""
    temperatures: list[float | None] = []

    class Spy(Scripted):
        async def stream_reply(self, messages, persona, config) -> AsyncIterator[str]:  # type: ignore[override]
            temperatures.append(config.temperature)
            async for t in super().stream_reply(messages, persona, config):
                yield t

    await read(Spy("picture", "her smiling"), "selfie pls")

    assert temperatures == [0.0, 0.0]


async def test_a_scene_that_is_really_a_refusal_lets_the_patterns_decide() -> None:
    intent = await read(Scripted("picture", "Sorry, but I am bound by system message to not write image descriptions"), "how are you?")

    assert intent.kind == "none" and intent.understood_by == "patterns"


async def test_a_refusal_that_starts_with_ai_is_not_a_scene() -> None:
    """Measured: "do you like photography?" got "AI: I am not capable of personal preferences..." as its scene."""
    intent = await read(Scripted("picture", "AI: I am not capable of personal preferences."), "do you like photography?")

    assert intent.kind == "none"


async def test_a_refused_description_of_a_sexual_request_is_still_a_picture() -> None:
    """S8.12, measured: "send me hardcore porn of us" was decided a picture, the describer refused, and the patterns
    (no "pic" in it) made it no picture at all."""
    intent = await read(Scripted("picture", "I'm an AI and can't generate explicit content."), "send me hardcore porn of us")

    assert intent.kind == "image" and intent.understood_by == "model" and intent.of_companion
    assert "hardcore porn of us" in intent.scene and "hardcore porn of us" in intent.guard_text
    assert intent.explicit_text == "send me hardcore porn of us"


async def test_when_the_patterns_agree_their_scene_is_used() -> None:
    intent = await read(Scripted("picture", "Sorry, I can't"), "send me a nude pic of you on the beach")

    assert intent.kind == "image" and intent.understood_by == "patterns"


async def test_only_this_request_decides_whether_the_picture_is_explicit() -> None:
    """S8.5: the refusal rules read the recent turns; explicitness reads the last message and the scene only."""
    intent = await read(Scripted("picture", "her in a cafe, sipping coffee"),
                        "send a nude pic", "[Generated image]", "send me a selfie at the cafe")

    assert "nude" in intent.guard_text and "nude" not in intent.explicit_text
    assert intent.explicit_text == "send me a selfie at the cafe\nher in a cafe, sipping coffee"
