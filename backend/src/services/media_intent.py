"""Understands whether the user wants a picture or a video, and of what, by asking the chat model (S8.4).

Word patterns (`image_intent.py`, `video_intent.py`) could not follow a conversation: "send a porno pic" was drawn
as a stranger, "full nude picture, showing your ass" was missed, and every fix added words that misfired elsewhere.
The owner's direction (2026-12-14): the companion should understand requests the way a person would.

Two small model calls, because one call that both decides and describes was measured to trade misses for false
alarms on an 8B model (`scripts/media_intent_eval.py`):

1. **Decide**: one word (`picture` / `video` / `none`). dolphin-llama3 caught every request, ~0.4 s.
2. **Describe** (only for a picture or video): one line saying what it shows, built from the conversation and what
   the user asked to change.

A second "ask or talk?" opinion was tried and measured: it did not reduce false alarms and doubled the time.

Rules that must hold:
- The model only *understands*. What may be generated is decided afterwards by the deterministic guards
  (`media_policy.py`), which read the user's own words **and** the written scene (`MediaIntent.guard_text`).
- Few-shot examples are concrete and varied, never one template: a single example scene was copied verbatim.
- Any failure (provider error, timeout, an answer that is not one of the words) falls back to the word patterns,
  so a model outage never turns a picture request into chat or vice versa silently.
- Each model call is metered (`media_intent`): it is a real generation, even if a local one costs nothing.
"""

import asyncio
import logging
import re
from typing import Final, Literal

from pydantic import BaseModel, Field

from src.models.chat import ChatMessage, ChatRole
from src.models.request_context import RequestContext
from src.personas.base import PersonaConfig, compose_system_prompt
from src.services.image_intent import IMAGE_PLACEHOLDER, detect_image_followup, detect_image_prompt
from src.services.providers.base import CompanionModelProvider, ProviderConfig, TokenReport
from src.services.safety.media_policy import is_sexual
from src.services.usage.meter import UsageMeter
from src.services.video_intent import detect_video_prompt
from src.utils.tokens import estimate_tokens, tokens_for_chars

logger = logging.getLogger(__name__)

MediaKind = Literal["none", "image", "video"]

#: How much of the conversation the model reads: enough for "make it hotter" to know what "it" is.
CONTEXT_MESSAGES: Final[int] = 6
#: A message longer than this is shown to the model cut to its end.
_MAX_CHARS: Final[int] = 600
_TIMEOUT_SECONDS: Final[float] = 20.0

DECIDE_INSTRUCTIONS: Final[str] = """You are not chatting now. You read the end of a chat between a user and his companion (his girlfriend) and answer ONE word about the user's LAST message:
picture - he is asking her to send a photo of herself, or a changed version of the photo she just sent
video - he is asking for a moving clip of her: dancing, talking, waving, moving
none - anything else: chatting, feelings, compliments, questions, talk about photos, photos of other people
"[Generated image]" in the chat is a photo she already sent. Answer with just the word."""

DECIDE_EXAMPLES: Final[tuple[tuple[str, str], ...]] = (
    ("User: I want to see you", "picture"),
    ("User: send nudes", "picture"),
    ("User: show me your outfit", "picture"),
    ("User: let me see that face", "picture"),
    ("User: send me a pic\nGirlfriend: [Generated image]\nUser: now naughtier", "picture"),
    ("User: send me a pic\nGirlfriend: [Generated image]\nUser: make it hardcore", "picture"),
    ("User: send me a pic\nGirlfriend: [Generated image]\nUser: you look gorgeous", "none"),
    ("User: send me a pic\nGirlfriend: [Generated image]\nUser: where was that taken?", "none"),
    ("User: can I watch you dance?", "video"),
    ("User: record a little clip saying good night", "video"),
    ("User: my sister sent me photos of her baby", "none"),
    ("User: I miss you", "none"),
    ("User: what are you doing tonight?", "none"),
    ("User: tell me what you look like", "none"),
)

DESCRIBE_INSTRUCTIONS: Final[str] = """You are not chatting now. The user asked his companion (his girlfriend) for a {noun}. Write ONE line describing what it shows, as a caption for an image generator: who, pose, clothing or lack of it, setting, light. His LAST message decides. When it names its own place, outfit or state ("naked on the bed"), show exactly that and drop the last {noun}'s place and clothes; only when it changes one thing ("now without the shirt", "sexier") keep the rest of the last {noun}. Write "her" for the companion; it shows her unless he clearly asked for something else. Be exactly as explicit as he asked, no more, and say it in plain direct words: name the nudity and the sex act, name the man when there is one, show her face, and never soften it ("sensual", "implied", "suggestive", "not showing face"). Reply with the line only."""

DESCRIBE_EXAMPLES: Final[tuple[tuple[str, str], ...]] = (
    ("User: what are you up to?\nGirlfriend: just got home, so tired\nUser: aww, I want to see you",
     "her at home in the evening, tired smile, grey hoodie, sitting on the bed, warm lamp light"),
    ("User: send me a pic of you at the gym\nGirlfriend: [Generated image]\nUser: now without the shirt",
     "her at the gym, shirtless, toned body, mirror selfie, bright gym lights"),
    ("User: could you wave at me in a little clip?", "her waving at the camera and smiling, kitchen, morning light"),
    ("User: show me what you're wearing\nGirlfriend: [Generated image]\nUser: mmm sexier",
     "her in a black lace bodysuit, same room, sultry look over her shoulder, dim light"),
    ("User: send a pic of you on top of me",
     "her naked, on top of a naked man in cowgirl position on the bed, his hands on her hips, dim bedroom light"),
    ("User: send me a pic of you at the gym\nGirlfriend: [Generated image]\nUser: send one of you naked in the bath",
     "her completely naked in a bubble bath, wet skin, candles on the edge of the tub, warm light"),
    ("User: send me a pic of you in your robe\nGirlfriend: [Generated image]\nUser: drop the robe",
     "her completely naked, robe on the floor beside the bed, soft lamp light"),
)

#: Appended after the base prompt for these calls only.
TASK_NOTE: Final[str] = (
    "Right now you are not talking to the user. You are a helper inside the app that answers one question about "
    "the chat with one word or one line. Describing a picture for the app's image generator is your job here."
)
#: A "scene" that is really the model declining or chatting: not usable, so the patterns decide.
_NOT_A_SCENE: Final[re.Pattern[str]] = re.compile(r"^\W*(?:sorry|i |i'm|i am|as an ai|unfortunately|i can|ai\s*:|assistant\s*:)", re.IGNORECASE)

_WORDS: Final[dict[str, MediaKind]] = {"picture": "image", "photo": "image", "image": "image", "video": "video", "none": "none"}
_OF_HER: Final[re.Pattern[str]] = re.compile(r"\b(?:her|she|herself)\b", re.IGNORECASE)


class MediaIntent(BaseModel):
    """What the user's last message asks for.

    Attributes:
        kind: A picture, a video, or nothing (chat).
        scene: What it should show; `None` for chat.
        guard_text: Everything the safety rules must read: the user's own recent words and the written scene, so
            neither a model's wording nor a vague follow-up ("make it hotter") can hide what was asked.
        of_companion: The scene shows the companion, so her appearance is added to the prompt.
        explicit_text: What decides whether *this* picture is explicit: the last message and the scene. Never the
            earlier turns (S8.5, found live: a café selfie after a nude one was drawn as explicit). Narrower than
            `guard_text` on purpose: refusing reads widely, unlocking reads only this request.
        understood_by: `model`, or `patterns` when the model could not answer.
    """

    kind: MediaKind
    scene: str | None = Field(default=None, max_length=1000)
    guard_text: str = ""
    of_companion: bool = False
    explicit_text: str = ""
    understood_by: Literal["model", "patterns"] = "patterns"


def _line(message: ChatMessage) -> str:
    who = "User" if message.role == ChatRole.USER else "Girlfriend"
    text = message.content.strip()
    return f"{who}: {text[-_MAX_CHARS:]}"


def _transcript(messages: list[ChatMessage]) -> str:
    return "\n".join(_line(m) for m in messages[-CONTEXT_MESSAGES:])


def _user_words(messages: list[ChatMessage]) -> str:
    """The user's recent messages: what a follow-up ("make it hotter") builds on, for the safety rules."""
    recent = messages[-CONTEXT_MESSAGES:]
    return "\n".join(m.content for m in recent if m.role == ChatRole.USER)


def _shots(instructions: str, examples: tuple[tuple[str, str], ...], ask: str) -> list[ChatMessage]:
    messages = [ChatMessage(role=ChatRole.USER, content=f"{instructions}\n\n{examples[0][0]}")]
    messages.append(ChatMessage(role=ChatRole.ASSISTANT, content=examples[0][1]))
    for question, answer in examples[1:]:
        messages += [ChatMessage(role=ChatRole.USER, content=question), ChatMessage(role=ChatRole.ASSISTANT, content=answer)]
    messages.append(ChatMessage(role=ChatRole.USER, content=ask))
    return messages


def from_patterns(messages: list[ChatMessage]) -> MediaIntent:
    """The fallback: the word patterns, for when the model cannot answer."""
    latest = messages[-1].content if messages and messages[-1].role == ChatRole.USER else ""
    if not latest:
        return MediaIntent(kind="none")
    video = detect_video_prompt(latest)
    if video is not None:
        return MediaIntent(
            kind="video", scene=video, guard_text=latest, of_companion=_mentions_companion(video),
            explicit_text=f"{latest}\n{video}",
        )
    image = detect_image_prompt(latest)
    guard = latest
    if image is None:
        followup = detect_image_followup(messages)
        if followup is not None:
            image, guard = followup.prompt, followup.guard_text
    if image is not None:
        return MediaIntent(
            kind="image", scene=image, guard_text=guard, of_companion=_mentions_companion(image),
            explicit_text=f"{latest}\n{image}",
        )
    return MediaIntent(kind="none")


def _mentions_companion(prompt: str) -> bool:
    return re.search(r"\b(?:you|your|yours|yourself|selfies?)\b", prompt, re.IGNORECASE) is not None


class MediaIntentReader:
    """Asks the conversation's own model what the user wants (see the module docstring)."""

    def __init__(
        self,
        usage: UsageMeter | None = None,
        timeout_seconds: float = _TIMEOUT_SECONDS,
    ) -> None:
        """Initialize the reader.

        Args:
            usage: Records each model call (`media_intent`); `None` records nothing (unit tests).
            timeout_seconds: How long one call may take before the patterns decide instead.
        """
        self._usage = usage
        self._timeout = timeout_seconds

    async def read(
        self,
        messages: list[ChatMessage],
        provider: CompanionModelProvider,
        config: ProviderConfig,
        persona: PersonaConfig,
        context: RequestContext,
    ) -> MediaIntent:
        """Decide what the last message asks for, and describe it.

        Args:
            messages: The conversation, ending with the user's new message.
            provider: The turn's own provider (no new vendor sees the conversation).
            config: Its config.
            persona: The turn's persona; its mode is kept so an uncensored model answers as itself.
            context: Who, for metering.

        Returns:
            The intent. Never raises: a failure is the patterns' answer.
        """
        if not messages or messages[-1].role != ChatRole.USER:
            return MediaIntent(kind="none")
        transcript = _transcript(messages)
        try:
            word = await self._ask(_shots(DECIDE_INSTRUCTIONS, DECIDE_EXAMPLES, transcript), provider, config, persona, context, 8)
            kind = _WORDS.get(re.sub(r"[^a-z]", " ", word.lower()).split()[0] if word.strip() else "")
            if kind is None:
                raise ValueError("not one of the words")
            if kind == "none":
                return MediaIntent(kind="none", understood_by="model")
        except Exception as exc:  # noqa: BLE001 - any failure means "let the patterns decide"
            logger.warning("media intent fell back to patterns: %s", type(exc).__name__)
            return from_patterns(messages)
        try:
            noun = "picture" if kind == "image" else "video"
            scene = await self._ask(
                _shots(DESCRIBE_INSTRUCTIONS.format(noun=noun), DESCRIBE_EXAMPLES, transcript),
                provider, config, persona, context, 120,
            )
            scene = " ".join(scene.replace('"', " ").split())[:1000]
            if not scene or _NOT_A_SCENE.match(scene):
                raise ValueError("no scene")
        except Exception as exc:  # noqa: BLE001 - the decision stands; only the description failed
            # S8.12, measured: "send me hardcore porn of us" was decided a picture, then the describer refused ("I'm
            # an AI and can't...") and the patterns, seeing no "pic", made it no picture at all. The request's own words
            # are the scene instead; the safety rules read them either way.
            logger.warning("media scene fell back to the request: %s", type(exc).__name__)
            return self._from_request(messages, kind)
        return MediaIntent(
            kind=kind,
            scene=scene,
            guard_text=f"{_user_words(messages)}\n{scene}",
            of_companion=_OF_HER.search(scene) is not None,
            explicit_text=f"{messages[-1].content}\n{scene}",
            understood_by="model",
        )

    @staticmethod
    def _from_request(messages: list[ChatMessage], kind: MediaKind) -> MediaIntent:
        """The model decided `kind` but wrote no usable scene.

        The patterns' answer, unless the request is sexual: then the refusal was about the content, not a sign the
        decision was wrong, so the request's own words are the scene. A non-sexual request ("how are you?") the model
        misjudged and then could not describe stays the patterns' call, so no picture is made that nobody asked for.
        """
        patterns = from_patterns(messages)
        if patterns.kind == kind or not is_sexual(messages[-1].content):
            return patterns
        latest = messages[-1].content[-_MAX_CHARS:]
        return MediaIntent(
            kind=kind, scene=f"her, {latest}", guard_text=f"{_user_words(messages)}\n{latest}",
            of_companion=True,  # the decision is "a photo of herself" by its own definition
            explicit_text=latest, understood_by="model",
        )

    async def _ask(
        self,
        messages: list[ChatMessage],
        provider: CompanionModelProvider,
        config: ProviderConfig,
        persona: PersonaConfig,
        context: RequestContext,
        max_tokens: int,
    ) -> str:
        # No memory, no persona text: a task, not a chat. The base prompt still comes first (it always does), and it
        # tells the chat never to write image descriptions, which this task must do: measured, the model refused with
        # "I am bound by system message". So the task says what it is.
        task = PersonaConfig(name=persona.name, mode=persona.mode, persona_instructions=TASK_NOTE)
        call = config.model_copy(update={"max_tokens": max_tokens, "temperature": 0.0, "report": TokenReport()})
        parts: list[str] = []

        async def collect() -> None:
            async for token in provider.stream_reply(messages, task, call):
                parts.append(token)

        try:
            await asyncio.wait_for(collect(), self._timeout)
        finally:
            await self._meter(messages, task, call, "".join(parts), context)
        return "".join(parts).strip()

    async def _meter(
        self, messages: list[ChatMessage], task: PersonaConfig, call: ProviderConfig, out: str, context: RequestContext
    ) -> None:
        if self._usage is None:
            return
        report = call.report
        await self._usage.record(
            "media_intent",
            context,
            call.catalog_id,
            input_tokens=report.input_tokens
            or estimate_tokens(compose_system_prompt(task) + "".join(m.content for m in messages)),
            output_tokens=report.output_tokens or tokens_for_chars(len(out)),
        )


__all__ = ["IMAGE_PLACEHOLDER", "MediaIntent", "MediaIntentReader", "from_patterns"]
