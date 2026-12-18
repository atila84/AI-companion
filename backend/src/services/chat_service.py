"""Orchestrates persona wrapping, provider resolution, and streaming for one chat turn."""

import logging
from typing import Literal
from collections.abc import AsyncIterator, Awaitable, Callable

from src.models.chat import ChatRequest, StreamChunk, StreamChunkType
from src.models.usage import UsageKind
from src.personas.base import PersonaConfig, compose_system_prompt
from src.services.usage.meter import UsageMeter
from src.utils.tokens import estimate_tokens, tokens_for_chars
from src.models.crisis_event import CrisisEvent
from src.models.request_context import RequestContext
from src.services.safety.crisis import CARE_INSTRUCTION, CrisisAssessment, CrisisLevel, crisis_message
from src.services.safety.crisis_log import CrisisEventLog, event_for, reply_event

#: Stable code for "this needs a verified adult"; the HTTP layer and the UI both recognise it.
AGE_VERIFICATION_REQUIRED = "age_verification_required"
from src.services.fake_media_filter import strip_fake_media
from src.services.media_intent import MediaIntent, MediaIntentReader, from_patterns
from src.services.image_intent import detect_image_followup, detect_image_prompt
from src.services.image_router import ImageProviderResolver
from src.services.provider_router import ProviderResolver
from src.services.providers.base import CompanionModelProvider, ProviderConfig, TokenReport
from src.services.providers.exceptions import ProviderConfigError, ProviderError
from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.image_content_guard import ImageContentGuard
from src.services.picture_check import PICTURE_FAILED, PictureCheck, is_solo
from src.services.safety.media_policy import (
    ExplicitDetails,
    explicit_details,
    is_sexual,
    media_prompt,
    shows_companion,
)
from src.services.safety.uncensored_guard import UncensoredSafetyGuard
from src.services.safety.video_content_guard import VideoContentGuard
from src.services.video_intent import detect_video_prompt
from src.services.video_router import VideoProviderResolver
from src.utils.sse import format_sse

logger = logging.getLogger(__name__)

#: Asked before a picture or video the model understood is made (S8.4): the plan and the daily allowance. Returns the
#: sentence to answer with instead, or `None` to go ahead. Routes build it; `None` means no such limits apply here.
MediaGate = Callable[[Literal["image", "video"]], Awaitable[str | None]]

#: What the user is told when a media backend fails (S8.3: the raw backend error reached the chat, found live).
IMAGE_UNAVAILABLE = "I couldn't make that picture right now: the picture service isn't responding. Try again in a little while."
VIDEO_UNAVAILABLE = "I couldn't make that video right now: the video service isn't responding. Try again in a little while."


class ChatService:
    """Turns a `ChatRequest` into a stream of SSE-framed `StreamChunk`s."""

    def __init__(
        self,
        resolver: ProviderResolver,
        safety_guard: UncensoredSafetyGuard,
        image_resolver: ImageProviderResolver,
        image_content_guard: ImageContentGuard,
        video_resolver: VideoProviderResolver,
        video_content_guard: VideoContentGuard,
        crisis_log: CrisisEventLog | None = None,
        usage: UsageMeter | None = None,
        media_intent: MediaIntentReader | None = None,
        picture_check: PictureCheck | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            resolver: Resolves each request to a provider, generation config,
                and whether that provider is uncensored.
            safety_guard: Crisis-phrase check. `check_request` runs
                unconditionally on every message before persona/provider
                resolution and before the image/video-intent branches;
                `wrap_stream` additionally scans the reply stream, but only
                when the resolved provider is uncensored (see SPEC.md §5).
            image_resolver: Resolves an image-generation turn to a provider
                and generation config.
            image_content_guard: Checks every image prompt against SPEC.md
                §5's hard exclusion list unconditionally, plus the
                companionship/intimate content-tier boundary when the
                resolved provider is not uncensored.
            video_resolver: Resolves a video-generation turn to a provider
                and generation config. Mirrors `image_resolver`.
            crisis_log: Records every crisis intervention (S3.2.2). `get_chat_service` always wires it;
                `None` (tests only) records nothing.
            media_intent: Understands picture and video requests with the turn's model (S8.4). `None` uses the
                word patterns only.
            usage: Records what each generation costs (S4.2.1). `get_chat_service` always wires it; `None`
                (tests only) records nothing.
            video_content_guard: Checks every video prompt the same way
                `image_content_guard` checks image prompts.
            picture_check: Looks at a finished picture of her alone and has it made again once if she appears twice
                (S8.11). `None` (tests, `PICTURE_CHECK_ENABLED=false`) shows every picture as made.
        """
        self._resolver = resolver
        self._safety_guard = safety_guard
        self._image_resolver = image_resolver
        self._image_content_guard = image_content_guard
        self._video_resolver = video_resolver
        self._video_content_guard = video_content_guard
        self._crisis_log = crisis_log
        self._usage = usage
        self._media_intent = media_intent
        self._picture_check = picture_check

    async def _record_crisis(self, event: CrisisEvent) -> None:
        """Record an intervention; whatever happens, the user still gets their resources.

        `DbCrisisEventLog` already never raises, but this is the one place a failure would otherwise
        withhold crisis support from someone who needs it, so it is guarded here as well.
        """
        if self._crisis_log is None:
            return
        try:
            await self._crisis_log.record(event)
        except Exception as exc:  # noqa: BLE001
            logger.error("crisis event NOT recorded: %s", type(exc).__name__)

    def generation_kind(self, request: ChatRequest) -> Literal["chat", "image", "video"]:
        """What this request will generate, by the same rules `stream_chunks` branches on.

        Routes use it to check the right fair-use allowance before anything is saved or streamed. It is the cheap
        word-pattern reading; a picture only the model understands (S8.4) is checked by the `MediaGate` instead.
        """
        latest = request.messages[-1].content if request.messages else None
        if latest and detect_video_prompt(latest) is not None:
            return "video"
        if latest and (detect_image_prompt(latest) is not None or detect_image_followup(request.messages) is not None):
            return "image"
        return "chat"

    def is_crisis(self, request: ChatRequest) -> bool:
        """Whether the latest message is a crisis disclosure that must be answered with resources.

        Routes use it so that **safety outranks the age gate**: someone typing "I want to die" while an
        uncensored model is selected must get crisis resources, not "age verification required".
        """
        return self._safety_guard.assess(request.messages).needs_support

    def requires_intimate_tier(self, request: ChatRequest, persona: PersonaConfig | None = None) -> bool:
        """Whether this request would use the 18+ tier: an uncensored model, or the intimate mode.

        This is the single definition of "the intimate tier". Routes use it to refuse an unverified
        user before anything is saved or streamed; `stream_chunks` enforces it again, fail-closed.

        Returns:
            `False` when the model cannot even be resolved: that error surfaces normally when streaming.
        """
        persona = persona or PersonaConfig()
        if persona.mode == "intimate":
            return True
        try:
            return self._resolver.resolve(request.model_id, persona)[2]
        except ProviderError:
            return False

    async def stream_response(
        self,
        request: ChatRequest,
        persona: PersonaConfig | None = None,
        *,
        intimate_allowed: bool = False,
        context: RequestContext | None = None,
        media_gate: MediaGate | None = None,
    ) -> AsyncIterator[str]:
        """Stream the reply as SSE-framed events.

        A thin framing wrapper over `stream_chunks`; see it for behavior.

        Args:
            request: The conversation to reply to.
            persona: Who is replying; `None` means the default persona.

        Yields:
            SSE `data:` lines, one per chunk.
        """
        async for chunk in self.stream_chunks(
            request, persona, intimate_allowed=intimate_allowed, context=context, media_gate=media_gate
        ):
            yield format_sse(chunk)

    async def stream_chunks(
        self,
        request: ChatRequest,
        persona: PersonaConfig | None = None,
        *,
        intimate_allowed: bool = False,
        context: RequestContext | None = None,
        media_gate: MediaGate | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Stream an SSE-framed companion reply for the given request.

        Args:
            request: The conversation to reply to, optionally naming a
                `model_id` and, for an auto-detected generation turn, an
                `image_model_id` / `video_model_id`.
            persona: Who is replying (the user's companion). `None` means the
                default persona, used for anonymous requests.
            intimate_allowed: Whether the caller has verified this user is an adult. **Defaults to
                `False`**: forgetting to pass it closes the 18+ tier rather than opening it.
            context: Who and where, recorded with any crisis intervention (no message text).

        Yields:
            Chunks: zero or more TOKEN chunks, or exactly one
            IMAGE chunk if the latest message was detected as an image
            request, followed by exactly one DONE chunk, or one ERROR chunk
            if generation failed or a safety guard intervened.
        """
        # The crisis screen runs first, on the raw message, whatever model, image or video path it would
        # take: image generation never reaches an LLM and has no self-moderation of its own, and SB 243
        # applies to every companion conversation (see safety/crisis.py and the published protocol).
        assessment = self._safety_guard.assess(request.messages)
        persona = persona or PersonaConfig()
        context = context or RequestContext()
        if assessment.needs_support:
            # Exactly one record per intervention, written here and nowhere else (S3.2.2).
            await self._record_crisis(event_for(assessment, context))
            yield StreamChunk(type=StreamChunkType.CRISIS, content=crisis_message(assessment))
            if assessment.pauses_companion:
                yield StreamChunk(type=StreamChunkType.DONE)
                return
            # A milder disclosure: the companion keeps talking, but is told to do so with care.
            persona = persona.model_copy(update={"safety_note": CARE_INSTRUCTION})

        try:
            provider, provider_config, is_uncensored = self._resolver.resolve(
                request.model_id, persona
            )
        except ProviderError as exc:
            yield StreamChunk(type=StreamChunkType.ERROR, content=str(exc))
            return

        if (is_uncensored or persona.mode == "intimate") and not intimate_allowed:
            # Defence in depth: routes refuse first (403), so this only trips if a caller forgot to.
            yield StreamChunk(type=StreamChunkType.ERROR, content=AGE_VERIFICATION_REQUIRED)
            return

        # Resolved before branching so image/video generation respects the
        # same companionship/intimate content boundary as text, instead of
        # always falling back to the uncensored backend regardless of mode.
        intent = await self._read_intent(request, provider, provider_config, persona, context)
        if intent.kind != "none" and intent.scene:
            refusal = await media_gate(intent.kind) if media_gate is not None else None
            if refusal is not None:
                yield StreamChunk(type=StreamChunkType.TOKEN, content=refusal)
                yield StreamChunk(type=StreamChunkType.DONE)
                return
            stream = self._stream_video_response if intent.kind == "video" else self._stream_image_response
            async for event in stream(
                intent.guard_text, intent.scene, is_uncensored,
                request.video_model_id if intent.kind == "video" else request.image_model_id,
                context, persona.appearance, intent.of_companion, intent.explicit_text or None, persona.face_key,
                request.messages[-1].content,
            ):
                yield event
            return

        if is_uncensored:
            # Uncensored providers get the non-moralizing system prompt
            # (personas/base.py) even when picked explicitly by model_id
            # rather than by persona mode.
            persona = persona.model_copy(update={"mode": "intimate"})

        input_tokens = estimate_tokens(
            compose_system_prompt(persona) + "".join(m.content for m in request.messages)
        )
        produced_chars = 0
        provider_config = provider_config.model_copy(update={"report": TokenReport()})  # this request's own
        try:
            stream = provider.stream_reply(request.messages, persona, provider_config)
            if is_uncensored:
                stream = self._safety_guard.wrap_stream(stream)  # scans what the model actually wrote

            async def metered(raw: AsyncIterator[str]) -> AsyncIterator[str]:
                nonlocal produced_chars
                async for token in raw:
                    produced_chars += len(token)  # what was generated and paid for, before any filtering
                    yield token

            async for token in strip_fake_media(metered(stream)):  # S8.1: never text pretending to be a picture
                yield StreamChunk(type=StreamChunkType.TOKEN, content=token)
            yield StreamChunk(type=StreamChunkType.DONE)
        except SafetyInterventionError:
            # The *reply* tripped the output scan on an uncensored model: the user still gets the resources.
            await self._record_crisis(reply_event(context))
            yield StreamChunk(
                type=StreamChunkType.CRISIS,
                content=crisis_message(CrisisAssessment(level=CrisisLevel.ACTIVE, category="suicide")),
            )
            yield StreamChunk(type=StreamChunkType.DONE)
        except ProviderError as exc:
            yield StreamChunk(type=StreamChunkType.ERROR, content=str(exc))
        finally:
            # Metered even when the reply was cut short (a client disconnect, a safety stop): the tokens
            # were still generated and paid for. Nothing is recorded if nothing was produced.
            if produced_chars:
                await self._meter(
                    "chat", context, provider_config.catalog_id,
                    # The vendor's own counts when it gave them (a cut-off stream usually did not), else estimates.
                    input_tokens=provider_config.report.input_tokens or input_tokens,
                    output_tokens=provider_config.report.output_tokens or tokens_for_chars(produced_chars),
                )

    async def _meter(self, kind: UsageKind, context: RequestContext, catalog_id: str | None, **amounts: int) -> None:
        """Record usage. `UsageMeter` never raises; this is only here so a missing meter (tests) is a no-op."""
        if self._usage is not None:
            await self._usage.record(kind, context, catalog_id, **amounts)

    async def _read_intent(
        self,
        request: ChatRequest,
        provider: CompanionModelProvider,
        config: ProviderConfig,
        persona: PersonaConfig,
        context: RequestContext,
    ) -> MediaIntent:
        """What the latest message asks for: the model's reading (S8.4), or the word patterns without a reader."""
        if self._media_intent is None:
            return from_patterns(request.messages)
        return await self._media_intent.read(request.messages, provider, config, persona, context)

    async def _stream_image_response(
        self, raw_message: str, prompt: str, is_uncensored: bool, model_id: str | None, context: RequestContext,
        appearance: str | None = None, of_companion: bool | None = None, explicit_text: str | None = None,
        face_key: str | None = None, asked: str | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Generate an image for `prompt` and stream it as SSE chunks.

        Args:
            raw_message: The user's original message, checked against the
                content guard in full — `prompt` alone can be missing
                descriptor words `detect_image_prompt` strands outside the
                extracted remainder (e.g. "show me a nude picture of you"
                extracts to just "you").
            prompt: The image description extracted by
                `services/image_intent.py::detect_image_prompt`, passed to
                the provider for generation.
            is_uncensored: Whether this request resolved to an uncensored
                text provider — gates the content-tier boundary check (SPEC.md
                §5's hard exclusion list is checked regardless).
            model_id: `ImageCatalogEntry.id` chosen by the client, or `None`
                to fall back to `Settings.default_image_model_id`.
            appearance: The companion's looks, added when the picture is of her.
            of_companion: Whether the picture shows the companion; `None` decides from the words.
            explicit_text: What decides whether this picture is explicit (`MediaIntent.explicit_text`); `None` uses
                `raw_message`.
            face_key: Her portrait's key (S8.7); sent to the backend only when the picture is of her.
            asked: The user's own last message; for an explicit picture it decides what is restated (S8.12, nudity,
                the act, something to wear). `None` uses `raw_message`.

        Yields:
            One IMAGE chunk followed by one DONE chunk, or one ERROR chunk if
            the content guard blocked the prompt or generation failed, or (S8.11) a TOKEN saying the picture did not
            come out right when a picture of her alone showed her twice on both attempts.
        """
        try:
            self._image_content_guard.check_prompt(raw_message, is_uncensored)
            provider, config = self._image_resolver.resolve(model_id)
            # Only reaches here if allowed (18+ tier and a checker). Decided by this request alone (S8.5), not by
            # the earlier turns the refusal rules read.
            explicit = is_sexual(explicit_text if explicit_text is not None else raw_message)
            self._image_content_guard.check_backend(raw_message, config.external)
            face = face_key if shows_companion(prompt, of_companion) else None
            # S8.12: what an explicit request asked for, restated plainly (the scene line softens it).
            details = explicit_details(asked if asked is not None else raw_message, prompt) if explicit else ExplicitDetails()
            config = config.model_copy(update={
                "explicit_allowed": explicit, "face_key": face, "nude": details.nude, "with_partner": details.with_partner,
            })
            full_prompt = media_prompt(prompt, appearance, explicit=explicit, of_companion=of_companion, details=details)
            image_url = await provider.generate_image(full_prompt, config)
            await self._meter("image", context, config.catalog_id, units=1)
            alone = not details.with_partner and is_solo(
                f"{prompt} {explicit_text if explicit_text is not None else raw_message}"
            )
            if self._picture_check is not None and shows_companion(prompt, of_companion) and not (
                await self._picture_check.passes(image_url, alone=alone)
            ):
                # S8.11: she came out twice (S8.20: also checked with other people or a partner in the picture). Made once more (a new seed); metered as a retry, which costs us but not
                # the user's allowance. The count of `image_retry` rows is how often pictures fail.
                logger.info("picture made again: more than one face")
                image_url = await provider.generate_image(full_prompt, config)
                await self._meter("image_retry", context, config.catalog_id, units=1)
                if not await self._picture_check.passes(image_url, alone=alone):
                    logger.warning("picture withheld: more than one face twice")
                    yield StreamChunk(type=StreamChunkType.TOKEN, content=PICTURE_FAILED)
                    yield StreamChunk(type=StreamChunkType.DONE)
                    return
            await self._image_content_guard.check_output(raw_message, image_url)
            yield StreamChunk(type=StreamChunkType.IMAGE, content=image_url)
            yield StreamChunk(type=StreamChunkType.DONE)
        except SafetyInterventionError as exc:
            # A refused request is answered like any other turn (S8.3, found live): as an error the user's message
            # stayed unanswered and was sent again and again. Nothing was generated, so nothing is metered.
            yield StreamChunk(type=StreamChunkType.TOKEN, content=str(exc))
            yield StreamChunk(type=StreamChunkType.DONE)
        except ProviderConfigError as exc:
            yield StreamChunk(type=StreamChunkType.ERROR, content=str(exc))  # written for the user
        except ProviderError as exc:
            # A backend's own message names hosts and libraries ("All connection attempts failed"): log the type only.
            logger.warning("image generation failed: %s", type(exc).__name__)
            yield StreamChunk(type=StreamChunkType.ERROR, content=IMAGE_UNAVAILABLE)

    async def _stream_video_response(
        self, raw_message: str, prompt: str, is_uncensored: bool, model_id: str | None, context: RequestContext,
        appearance: str | None = None, of_companion: bool | None = None, explicit_text: str | None = None,
        face_key: str | None = None, asked: str | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Generate a video for `prompt` and stream it as SSE chunks.

        Mirrors `_stream_image_response` (`face_key` and `asked` are unused: sexual video stays refused). Args and
        behavior are the same,
        substituting the video resolver/guard for the image ones; `model_id`
        is a `VideoCatalogEntry.id`, or `None` for
        `Settings.default_video_model_id`.

        Yields:
            One VIDEO chunk followed by one DONE chunk, or one ERROR chunk if
            the content guard blocked the prompt or generation failed.
        """
        try:
            self._video_content_guard.check_prompt(raw_message, is_uncensored)
            provider, config = self._video_resolver.resolve(model_id)
            video_url = await provider.generate_video(media_prompt(prompt, appearance, of_companion=of_companion), config)
            await self._meter("video", context, config.catalog_id, units=1)
            await self._video_content_guard.check_output(raw_message, video_url)
            yield StreamChunk(type=StreamChunkType.VIDEO, content=video_url)
            yield StreamChunk(type=StreamChunkType.DONE)
        except SafetyInterventionError as exc:
            # A refused request is answered like any other turn (S8.3, found live): as an error the user's message
            # stayed unanswered and was sent again and again. Nothing was generated, so nothing is metered.
            yield StreamChunk(type=StreamChunkType.TOKEN, content=str(exc))
            yield StreamChunk(type=StreamChunkType.DONE)
        except ProviderConfigError as exc:
            yield StreamChunk(type=StreamChunkType.ERROR, content=str(exc))  # written for the user
        except ProviderError as exc:
            # A backend's own message names hosts and libraries ("All connection attempts failed"): log the type only.
            logger.warning("video generation failed: %s", type(exc).__name__)
            yield StreamChunk(type=StreamChunkType.ERROR, content=VIDEO_UNAVAILABLE)
