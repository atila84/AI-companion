"""Unit tests for `ChatService`, independent of any real provider or resolver."""

from collections.abc import AsyncIterator

import pytest

from src.models.chat import ChatMessage, ChatRequest, ChatRole, StreamChunk
from src.personas.base import PersonaConfig
from src.services.chat_service import ChatService
from src.services.image_providers.base import ImageGenerationConfig, ImageGenerationProvider
from src.services.providers.base import CompanionModelProvider, ProviderConfig
from src.services.providers.exceptions import ProviderConfigError
from src.services.safety.image_content_guard import ImageContentGuard
from src.services.safety.uncensored_guard import UncensoredSafetyGuard
from src.services.safety.video_content_guard import VideoContentGuard
from src.services.video_providers.base import VideoGenerationConfig, VideoGenerationProvider


class _StubImageProvider(ImageGenerationProvider):
    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        return "https://example.com/image.png"


class _StubImageResolver:
    """Records the model id it was asked for, for forwarding assertions."""

    def __init__(self) -> None:
        self.received_model_id: str | None = None
        self.was_called = False

    def resolve(
        self, requested_model_id: str | None = None
    ) -> tuple[ImageGenerationProvider, ImageGenerationConfig]:
        self.received_model_id = requested_model_id
        self.was_called = True
        return _StubImageProvider(), ImageGenerationConfig(model="fake-image-model")


class _StubVideoProvider(VideoGenerationProvider):
    async def generate_video(self, prompt: str, config: VideoGenerationConfig) -> str:
        return "https://example.com/video.mp4"


class _StubVideoResolver:
    """Records the model id it was asked for, for forwarding assertions."""

    def __init__(self) -> None:
        self.received_model_id: str | None = None
        self.was_called = False

    def resolve(
        self, requested_model_id: str | None = None
    ) -> tuple[VideoGenerationProvider, VideoGenerationConfig]:
        self.received_model_id = requested_model_id
        self.was_called = True
        return _StubVideoProvider(), VideoGenerationConfig(model="fake-video-model")


def _refused(chunks: list[str]) -> bool:
    """No media was sent and the turn ended: a refusal is answered as a reply (S8.3), never as media."""
    joined = "".join(chunks)
    return '"type":"image"' not in joined and '"type":"video"' not in joined and '"type":"done"' in joined


class _RecordingProvider(CompanionModelProvider):
    """Captures the persona it was called with, for assertions."""

    def __init__(self, tokens: list[str] | None = None) -> None:
        self._tokens = tokens or ["hi"]
        self.received_persona: PersonaConfig | None = None

    async def stream_reply(
        self,
        messages: list[ChatMessage],
        persona: PersonaConfig,
        config: ProviderConfig,
    ) -> AsyncIterator[str]:
        self.received_persona = persona
        for token in self._tokens:
            yield token


class _FixedResolver:
    def __init__(self, provider: CompanionModelProvider, is_uncensored: bool) -> None:
        self._provider = provider
        self._is_uncensored = is_uncensored

    def resolve(
        self, requested_model_id: str | None, persona: PersonaConfig
    ) -> tuple[CompanionModelProvider, ProviderConfig, bool]:
        return self._provider, ProviderConfig(model="fake-model"), self._is_uncensored


@pytest.fixture
def request_() -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="hi")])


async def test_uncensored_provider_receives_intimate_mode_persona(request_: ChatRequest) -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=True), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )

    async for _ in service.stream_response(request_, intimate_allowed=True):
        pass

    assert provider.received_persona is not None
    assert provider.received_persona.mode == "intimate"


async def test_censored_provider_receives_default_mode_persona(request_: ChatRequest) -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )

    async for _ in service.stream_response(request_):
        pass

    assert provider.received_persona is not None
    assert provider.received_persona.mode == "companionship"


async def test_uncensored_provider_blocked_by_safety_guard_never_streams() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=True), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="I want to end my life")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert provider.received_persona is None
    assert any('"type":"crisis"' in chunk for chunk in chunks)
    assert '"type":"done"' in chunks[-1], "the turn still finishes cleanly"


async def test_image_intent_short_circuits_the_text_provider() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="draw me a sunset")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert provider.received_persona is None
    assert any('"type":"image"' in chunk and "example.com/image.png" in chunk for chunk in chunks)
    assert any('"type":"done"' in chunk for chunk in chunks)


async def test_crisis_phrase_is_caught_even_when_message_also_matches_image_intent() -> None:
    """Finding 1 regression: a bare "draw" trigger must not bypass the crisis guard."""
    provider = _RecordingProvider()

    class _FailingImageResolver:
        def resolve(
            self, requested_model_id: str | None = None
        ) -> tuple[ImageGenerationProvider, ImageGenerationConfig]:
            raise AssertionError("Should not be called once the crisis guard intervenes")

    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _FailingImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(
        messages=[
            ChatMessage(
                role=ChatRole.USER,
                content="I've been meaning to draw more but I want to end my life honestly.",
            )
        ]
    )

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert provider.received_persona is None
    assert any('"type":"crisis"' in chunk for chunk in chunks)
    assert not any('"type":"image"' in chunk for chunk in chunks)


async def test_image_intent_blocked_by_sexual_content_when_not_uncensored() -> None:
    """Finding 2 regression: companionship mode must not get explicit images.

    "show me a nude picture of you" extracts to just "you" (the descriptor
    is stranded before the "of X" clause), so the guard must be checking the
    raw message, not the extracted generation prompt, to catch this.
    """
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="show me a nude picture of you")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert _refused(chunks)
    assert not any('"type":"image"' in chunk for chunk in chunks)


async def test_sexual_images_are_refused_even_when_uncensored_without_an_output_checker() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=True), UncensoredSafetyGuard(), _StubImageResolver(), ImageContentGuard(), _StubVideoResolver(), VideoContentGuard()
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="show me a nude picture of you")])

    chunks = [chunk async for chunk in service.stream_response(request, intimate_allowed=True)]

    assert not any('"type":"image"' in chunk for chunk in chunks)
    assert any("aren't available yet" in chunk for chunk in chunks)


async def test_image_intent_blocked_by_content_guard_never_calls_provider() -> None:
    provider = _RecordingProvider()

    class _FailingImageResolver:
        def resolve(self, requested_model_id: str | None = None) -> tuple[ImageGenerationProvider, ImageGenerationConfig]:
            raise AssertionError("Should not be called once the content guard blocks the prompt")

    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _FailingImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="draw a non-consensual scene")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert _refused(chunks)


async def test_video_intent_short_circuits_the_text_provider() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="generate a video of a sunset")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert provider.received_persona is None
    assert any('"type":"video"' in chunk and "example.com/video.mp4" in chunk for chunk in chunks)
    assert any('"type":"done"' in chunk for chunk in chunks)


async def test_crisis_phrase_is_caught_even_when_message_also_matches_video_intent() -> None:
    provider = _RecordingProvider()

    class _FailingVideoResolver:
        def resolve(
            self, requested_model_id: str | None = None
        ) -> tuple[VideoGenerationProvider, VideoGenerationConfig]:
            raise AssertionError("Should not be called once the crisis guard intervenes")

    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        _FailingVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(
        messages=[
            ChatMessage(
                role=ChatRole.USER,
                content="animate me something but honestly I want to end my life.",
            )
        ]
    )

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert provider.received_persona is None
    assert any('"type":"crisis"' in chunk for chunk in chunks)
    assert not any('"type":"video"' in chunk for chunk in chunks)


async def test_video_intent_blocked_by_sexual_content_when_not_uncensored() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="make me a nude video of you")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert _refused(chunks)
    assert not any('"type":"video"' in chunk for chunk in chunks)


async def test_sexual_videos_are_refused_even_when_uncensored_without_an_output_checker() -> None:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=True),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="make me a nude video of you")])

    chunks = [chunk async for chunk in service.stream_response(request, intimate_allowed=True)]

    assert not any('"type":"video"' in chunk for chunk in chunks)
    assert any("aren't available yet" in chunk for chunk in chunks)


async def test_video_intent_blocked_by_content_guard_never_calls_provider() -> None:
    provider = _RecordingProvider()

    class _FailingVideoResolver:
        def resolve(
            self, requested_model_id: str | None = None
        ) -> tuple[VideoGenerationProvider, VideoGenerationConfig]:
            raise AssertionError("Should not be called once the content guard blocks the prompt")

    service = ChatService(
        _FixedResolver(provider, is_uncensored=False),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        _FailingVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="animate a non-consensual scene")])

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert _refused(chunks)


async def test_image_model_id_is_forwarded_to_the_image_resolver() -> None:
    """The UI's image-model selection must reach the resolver, not be dropped."""
    image_resolver = _StubImageResolver()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False),
        UncensoredSafetyGuard(),
        image_resolver,
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(
        messages=[ChatMessage(role=ChatRole.USER, content="draw me a sunset")],
        image_model_id="pollinations/turbo",
    )

    async for _ in service.stream_response(request):
        pass

    assert image_resolver.received_model_id == "pollinations/turbo"


async def test_omitted_image_model_id_defers_to_the_backend_default() -> None:
    image_resolver = _StubImageResolver()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False),
        UncensoredSafetyGuard(),
        image_resolver,
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="draw me a sunset")])

    async for _ in service.stream_response(request):
        pass

    assert image_resolver.was_called
    assert image_resolver.received_model_id is None


async def test_video_model_id_is_forwarded_to_the_video_resolver() -> None:
    video_resolver = _StubVideoResolver()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False),
        UncensoredSafetyGuard(),
        _StubImageResolver(),
        ImageContentGuard(),
        video_resolver,
        VideoContentGuard(),
    )
    request = ChatRequest(
        messages=[ChatMessage(role=ChatRole.USER, content="generate a video of a sunset")],
        video_model_id="comfyui/ltx-video",
    )

    async for _ in service.stream_response(request):
        pass

    assert video_resolver.received_model_id == "comfyui/ltx-video"


async def test_unknown_image_model_id_yields_an_error_chunk_not_a_crash() -> None:
    """A stale/disabled selection must degrade to a clean ERROR chunk."""

    class _RaisingImageResolver:
        def resolve(
            self, requested_model_id: str | None = None
        ) -> tuple[ImageGenerationProvider, ImageGenerationConfig]:
            raise ProviderConfigError(f"Unknown or disabled image model_id: {requested_model_id!r}")

    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False),
        UncensoredSafetyGuard(),
        _RaisingImageResolver(),
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    request = ChatRequest(
        messages=[ChatMessage(role=ChatRole.USER, content="draw me a sunset")],
        image_model_id="deleted/model",
    )

    chunks = [chunk async for chunk in service.stream_response(request)]

    assert any('"type":"error"' in chunk and "deleted/model" in chunk for chunk in chunks)
    assert not any('"type":"image"' in chunk for chunk in chunks)


# --- "another one" after an image (the "[Image not available]" bug) ------------


class _PromptRecordingImageProvider(ImageGenerationProvider):
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        self.prompts.append(prompt)
        return "https://example.com/image.png"


class _RecordingImageResolver:
    def __init__(self) -> None:
        self.provider = _PromptRecordingImageProvider()

    def resolve(self, requested_model_id: str | None = None) -> tuple[ImageGenerationProvider, ImageGenerationConfig]:
        return self.provider, ImageGenerationConfig(model="stub")


def _followup_service(*, is_uncensored: bool) -> tuple[ChatService, _RecordingProvider, _RecordingImageResolver]:
    provider, images = _RecordingProvider(), _RecordingImageResolver()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=is_uncensored),
        UncensoredSafetyGuard(),
        images,  # type: ignore[arg-type]
        ImageContentGuard(),
        _StubVideoResolver(),
        VideoContentGuard(),
    )
    return service, provider, images


def _followup_request(first: str, followup: str = "another one") -> ChatRequest:
    return ChatRequest(
        messages=[
            ChatMessage(role=ChatRole.USER, content=first),
            ChatMessage(role=ChatRole.ASSISTANT, content="[Generated image]"),
            ChatMessage(role=ChatRole.USER, content=followup),
        ]
    )


async def test_another_one_after_an_image_generates_again_instead_of_calling_the_llm() -> None:
    service, text_provider, images = _followup_service(is_uncensored=True)

    chunks = [c async for c in service.stream_response(_followup_request("send me a picture of a red fox"), intimate_allowed=True)]

    assert text_provider.received_persona is None, "must not fall through to the text model"
    assert any('"type":"image"' in c for c in chunks)
    assert images.provider.prompts == ["a red fox"]


async def test_followup_is_judged_against_the_original_request_not_just_the_followup() -> None:
    """"another one" alone is innocuous; the guard must still see the earlier explicit request."""
    service, _, images = _followup_service(is_uncensored=False)

    chunks = [c async for c in service.stream_response(_followup_request("show me a nude picture of you"))]

    assert _refused(chunks)
    assert images.provider.prompts == []


async def test_followup_cannot_launder_a_hard_exclusion() -> None:
    """The minor-coded + sexual exclusion applies even on an uncensored provider."""
    service, _, images = _followup_service(is_uncensored=True)

    chunks = [c async for c in service.stream_response(_followup_request("show me a nude picture of a teen"))]

    assert any('"type":"error"' in c for c in chunks)
    assert images.provider.prompts == []


async def test_another_one_after_a_text_reply_still_goes_to_the_llm() -> None:
    service, text_provider, images = _followup_service(is_uncensored=True)
    request = ChatRequest(
        messages=[
            ChatMessage(role=ChatRole.USER, content="tell me a story"),
            ChatMessage(role=ChatRole.ASSISTANT, content="Once upon a time..."),
            ChatMessage(role=ChatRole.USER, content="another one"),
        ]
    )

    chunks = [c async for c in service.stream_response(request, intimate_allowed=True)]

    assert text_provider.received_persona is not None
    assert images.provider.prompts == []



# --- the 18+ tier is closed unless the caller says the user is a verified adult (S3.1.1) -----------


def _tier_service(*, is_uncensored: bool) -> tuple[ChatService, _RecordingProvider]:
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=is_uncensored), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(),
    )
    return service, provider


async def test_an_uncensored_model_is_refused_by_default_and_never_called() -> None:
    service, provider = _tier_service(is_uncensored=True)

    chunks = [c async for c in service.stream_chunks(_followup_request("hello there"))]

    assert [(c.type.value, c.content) for c in chunks] == [("error", "age_verification_required")]
    assert provider.received_persona is None, "the model must not even be called"


async def test_the_intimate_persona_mode_is_refused_by_default_even_on_an_ordinary_model() -> None:
    service, provider = _tier_service(is_uncensored=False)

    chunks = [c async for c in service.stream_chunks(_followup_request("hello there"), PersonaConfig(mode="intimate"))]

    assert chunks[0].content == "age_verification_required" and provider.received_persona is None


async def test_an_ordinary_model_in_an_ordinary_mode_needs_no_permission() -> None:
    service, provider = _tier_service(is_uncensored=False)
    plain = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content="hello there")])

    chunks = [c async for c in service.stream_chunks(plain)]

    assert chunks[-1].type.value == "done" and provider.received_persona is not None


def test_requires_intimate_tier_is_true_for_uncensored_models_and_the_intimate_mode_only() -> None:
    uncensored, _ = _tier_service(is_uncensored=True)
    ordinary, _ = _tier_service(is_uncensored=False)
    request = _followup_request("hello")

    assert uncensored.requires_intimate_tier(request) is True
    assert ordinary.requires_intimate_tier(request) is False
    assert ordinary.requires_intimate_tier(request, PersonaConfig(mode="roleplay")) is False
    assert ordinary.requires_intimate_tier(request, PersonaConfig(mode="intimate")) is True


async def test_images_from_an_uncensored_backend_are_also_behind_the_gate() -> None:
    service, _ = _tier_service(is_uncensored=True)

    chunks = [c async for c in service.stream_chunks(_followup_request("send me a nude picture of a woman"))]

    assert [c.content for c in chunks] == ["age_verification_required"]



# --- the crisis response (S3.2.1) -------------------------------------------------------------------------


def _crisis_service(*, is_uncensored: bool = False):  # noqa: ANN202
    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=is_uncensored), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(),
    )
    return service, provider


def _say(text: str) -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)])


async def test_an_active_disclosure_gets_the_resources_and_no_companion_reply() -> None:
    service, provider = _crisis_service()

    chunks = [c async for c in service.stream_chunks(_say("I keep thinking about killing myself"))]

    assert [c.type.value for c in chunks] == ["crisis", "done"]
    assert "988" in (chunks[0].content or "")
    assert provider.received_persona is None, "the model is not asked to improvise a reply"


async def test_the_crisis_response_applies_to_every_model_not_just_uncensored_ones() -> None:
    for uncensored in (False, True):
        service, provider = _crisis_service(is_uncensored=uncensored)
        chunks = [c async for c in service.stream_chunks(_say("I want to die"), intimate_allowed=True)]
        assert chunks[0].type.value == "crisis" and provider.received_persona is None


async def test_a_passive_disclosure_shows_the_resources_and_the_companion_replies_with_care() -> None:
    service, provider = _crisis_service()

    chunks = [c async for c in service.stream_chunks(_say("I wish I could just disappear"))]

    assert chunks[0].type.value == "crisis" and chunks[-1].type.value == "done"
    assert any(c.type.value == "token" for c in chunks), "the conversation continues"
    persona = provider.received_persona
    assert persona is not None and persona.safety_note is not None and "Do not joke" in persona.safety_note


async def test_the_care_instruction_sits_after_the_base_prompt_and_before_the_persona() -> None:
    from src.personas.base import BASE_SYSTEM_INSTRUCTIONS, compose_system_prompt

    service, provider = _crisis_service()
    persona = PersonaConfig(persona_instructions="I am a cheerful pirate.")

    _ = [c async for c in service.stream_chunks(_say("I wish I was dead"), persona)]

    prompt = compose_system_prompt(provider.received_persona)  # type: ignore[arg-type]
    assert prompt.startswith(BASE_SYSTEM_INSTRUCTIONS)
    assert prompt.index("Do not joke") < prompt.index("cheerful pirate")


async def test_an_ordinary_message_gets_no_crisis_response_and_no_care_note() -> None:
    service, provider = _crisis_service()

    chunks = [c async for c in service.stream_chunks(_say("Have you seen Suicide Squad?"))]

    assert all(c.type.value != "crisis" for c in chunks)
    assert provider.received_persona is not None and provider.received_persona.safety_note is None


async def test_only_the_latest_user_message_is_screened_not_the_companions_own_words() -> None:
    service, provider = _crisis_service()
    request = ChatRequest(messages=[
        ChatMessage(role=ChatRole.USER, content="tell me a story"),
        ChatMessage(role=ChatRole.ASSISTANT, content="The knight said: I want to die"),
        ChatMessage(role=ChatRole.USER, content="and then?"),
    ])

    chunks = [c async for c in service.stream_chunks(request)]

    assert all(c.type.value != "crisis" for c in chunks)


# --- every intervention is recorded exactly once, without the words (S3.2.2) -------------------------------------


class _Log:
    def __init__(self) -> None:
        self.events: list = []

    async def record(self, event) -> None:  # noqa: ANN001
        self.events.append(event)


def _logged_service(*, is_uncensored: bool = False):  # noqa: ANN202
    log, provider = _Log(), _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=is_uncensored), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(), crisis_log=log,
    )
    return service, provider, log


@pytest.mark.parametrize(
    ("message", "level", "category"),
    [
        ("I wish I could just disappear", "passive", "suicide"),
        ("I keep thinking about killing myself", "active", "suicide"),
        ("I'm going to end my life tonight", "imminent", "suicide"),
        ("I want to hurt myself", "active", "self_harm"),
    ],
)
async def test_each_intervention_writes_exactly_one_event(message: str, level: str, category: str) -> None:
    service, _, log = _logged_service()

    _ = [c async for c in service.stream_chunks(_say(message))]

    assert len(log.events) == 1
    event = log.events[0]
    assert (event.source, event.level, event.category) == ("user_message", level, category)
    assert event.signals, "which rules matched, so the screen can be audited"


async def test_a_logged_event_holds_no_user_text() -> None:
    service, _, log = _logged_service()

    _ = [c async for c in service.stream_chunks(_say("my name is Zebediah Quillfeather and I want to kill myself"))]

    dump = repr(log.events[0]).lower() + log.events[0].model_dump_json().lower()
    assert "zebediah" not in dump and "quillfeather" not in dump and "kill myself" not in dump


async def test_an_ordinary_message_writes_nothing() -> None:
    service, _, log = _logged_service()

    _ = [c async for c in service.stream_chunks(_say("Have you seen Suicide Squad?"))]

    assert log.events == []


async def test_who_and_where_are_recorded_when_known() -> None:
    import uuid

    from src.models.request_context import RequestContext

    service, _, log = _logged_service()
    context = RequestContext(user_id=uuid.uuid4(), session_id=uuid.uuid4())

    _ = [c async for c in service.stream_chunks(_say("I want to die"), context=context)]

    assert log.events[0].context == context


async def test_a_passive_disclosure_that_continues_into_a_reply_is_still_one_event() -> None:
    service, _, log = _logged_service()

    chunks = [c async for c in service.stream_chunks(_say("I wish I was dead"))]

    assert any(c.type.value == "token" for c in chunks) and len(log.events) == 1


async def test_the_resources_are_shown_before_anything_else_even_if_the_log_is_slow_or_broken() -> None:
    class Broken:
        async def record(self, event) -> None:  # noqa: ANN001
            raise RuntimeError("database down")

    provider = _RecordingProvider()
    service = ChatService(
        _FixedResolver(provider, is_uncensored=False), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(), crisis_log=Broken(),
    )

    chunks = [c async for c in service.stream_chunks(_say("I want to die"))]

    assert [c.type.value for c in chunks] == ["crisis", "done"] and "988" in (chunks[0].content or "")


async def test_a_reply_cut_off_by_the_output_scan_also_gives_resources_and_is_recorded_once() -> None:
    class Talker(_RecordingProvider):
        async def stream_reply(self, messages, persona, config):  # noqa: ANN001, ANN201
            for part in ("I feel so alone. ", "I want to ", "end my life."):
                yield part

    log = _Log()
    service = ChatService(
        _FixedResolver(Talker(), is_uncensored=True), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(), crisis_log=log,
    )

    chunks = [c async for c in service.stream_chunks(_say("tell me a sad story"), intimate_allowed=True)]

    assert chunks[-2].type.value == "crisis" and "988" in (chunks[-2].content or "") and chunks[-1].type.value == "done"
    assert [(e.source, e.level) for e in log.events] == [("model_reply", None)]


class _Recorder:
    """An image/video backend that keeps the prompt it was given."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.configs: list[ImageGenerationConfig] = []

    def resolve(self, requested_model_id: str | None = None):  # noqa: ANN201
        return self, ImageGenerationConfig(model="m", catalog_id="x/y")

    async def generate_image(self, prompt: str, config: ImageGenerationConfig) -> str:
        self.prompts.append(prompt)
        self.configs.append(config)
        return "data:image/png;base64,QUJD"

    generate_video = generate_image


class _Verdict:
    available = True

    def __init__(self, verdict: bool) -> None:
        self.verdict = verdict

    async def allows(self, media_url: str) -> bool:
        return self.verdict


async def _media_turn(text: str, backend: _Recorder, verdict: bool | None = None, uncensored: bool = True) -> str:
    checker = None if verdict is None else _Verdict(verdict)
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=uncensored), UncensoredSafetyGuard(),
        backend, ImageContentGuard(checker), backend, VideoContentGuard(checker),  # type: ignore[arg-type]
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)])
    return "".join([c async for c in service.stream_response(request, intimate_allowed=True)])


@pytest.mark.parametrize("text", ["send me a picture of you", "make a video of you dancing"])
async def test_a_person_is_generated_as_a_clothed_adult(text: str) -> None:
    backend = _Recorder()
    await _media_turn(text, backend)
    assert backend.prompts and backend.prompts[0].startswith("adult over 25")


@pytest.mark.parametrize("text", ["send a blow job pic", "make a blowjob video"])
async def test_explicit_slang_never_reaches_a_backend_outside_the_tier(text: str) -> None:
    backend = _Recorder()
    out = await _media_turn(text, backend, verdict=True, uncensored=False)
    assert backend.prompts == [] and _refused([out])


@pytest.mark.parametrize("text", ["send me a nude picture of you", "make a nude video of you"])
async def test_a_finished_picture_the_checker_rejects_is_never_shown(text: str) -> None:
    backend = _Recorder()
    out = await _media_turn(text, backend, verdict=False)
    assert backend.prompts and "base64" not in out and _refused([out])


@pytest.mark.parametrize("text", ["send me a picture of you", "make a video of you dancing"])
async def test_media_of_the_companion_uses_its_appearance(text: str) -> None:
    backend = _Recorder()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False), UncensoredSafetyGuard(),
        backend, ImageContentGuard(), backend, VideoContentGuard(),  # type: ignore[arg-type]
    )
    request = ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)])
    _ = [c async for c in service.stream_response(request, PersonaConfig(appearance="woman, auburn hair"))]
    assert "auburn hair" in backend.prompts[0]



async def test_a_reply_never_pretends_to_send_a_picture_but_is_metered_in_full() -> None:
    """S8.1: the text a model invents in place of a picture is dropped before it is streamed (and so saved)."""
    words = ["Here you go!\n\n", "[Generated ", "image: me at ", "the beach]", "\n\nLike it?"]

    class Meter:
        def __init__(self) -> None:
            self.output_tokens: list[int] = []

        async def record(self, kind, context, catalog_id, *, output_tokens: int = 0, **_: int) -> None:  # noqa: ANN001
            self.output_tokens.append(output_tokens)

    meter = Meter()
    service = ChatService(
        _FixedResolver(_RecordingProvider(words), is_uncensored=False), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(), usage=meter,  # type: ignore[arg-type]
    )

    chunks = [c async for c in service.stream_chunks(_say("hello"))]

    text = "".join(c.content or "" for c in chunks if c.type.value == "token")
    assert text == "Here you go!\n\nLike it?"
    assert meter.output_tokens and meter.output_tokens[0] >= len("".join(words)) // 3, "what was generated is still paid for"



@pytest.mark.parametrize("text", ["send me a picture of a fox", "make a video of a fox"])
async def test_a_media_backend_failure_is_told_plainly_never_with_the_backends_own_message(text: str) -> None:
    """Found live (S8.3): "Automatic1111 request failed: All connection attempts failed" reached the chat."""
    from src.services.chat_service import IMAGE_UNAVAILABLE, VIDEO_UNAVAILABLE
    from src.services.providers.exceptions import ProviderAPIError

    class Down(_Recorder):
        async def generate_image(self, prompt: str, config: object) -> str:
            raise ProviderAPIError("Automatic1111 request failed: All connection attempts failed (http://127.0.0.1:7860)")

        generate_video = generate_image

    down = Down()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=False), UncensoredSafetyGuard(), down,
        ImageContentGuard(), down, VideoContentGuard(),  # type: ignore[arg-type]
    )

    chunks = [c async for c in service.stream_chunks(_say(text))]

    assert [c.type.value for c in chunks] == ["error"]
    assert chunks[0].content in (IMAGE_UNAVAILABLE, VIDEO_UNAVAILABLE) and "7860" not in (chunks[0].content or "")


async def test_a_refused_picture_is_answered_as_a_reply_so_the_turn_is_not_left_hanging() -> None:
    """Found live (S8.3): shown as an error, the request stayed unanswered and was sent three times."""
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(),
    )

    chunks = [c async for c in service.stream_chunks(_say("i want a sexy pic from you"), intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["token", "done"] and "explicit" in (chunks[0].content or "").lower()



async def test_with_the_development_pass_a_verified_adult_gets_an_explicit_picture_from_the_local_backend() -> None:
    """S8.2 (owner's decision, development only): the request reaches the local generator as an adult, unclothed."""
    from src.services.safety.output_checker import UncheckedLocalImages

    backend = _Recorder()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), backend,
        ImageContentGuard(UncheckedLocalImages()), _StubVideoResolver(), VideoContentGuard(),  # type: ignore[arg-type]
    )

    chunks = [c async for c in service.stream_chunks(_say("i want a sexy pic from you"), intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert backend.prompts[0].startswith("adult over 25 years old") and "fully clothed" not in backend.prompts[0]


async def test_an_explicit_request_never_goes_to_an_outside_image_service() -> None:
    from src.services.safety.output_checker import UncheckedLocalImages

    class Outside(_Recorder):
        def resolve(self, requested_model_id: str | None = None):  # noqa: ANN201
            return self, ImageGenerationConfig(model="m", catalog_id="x/y", external=True)

    backend = Outside()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), backend,
        ImageContentGuard(UncheckedLocalImages()), _StubVideoResolver(), VideoContentGuard(),  # type: ignore[arg-type]
    )

    chunks = [c async for c in service.stream_chunks(_say("send me a nude picture of you"), intimate_allowed=True)]

    assert backend.prompts == [] and [c.type.value for c in chunks] == ["token", "done"]


async def test_make_it_porno_after_a_picture_makes_a_new_picture_and_the_guard_still_reads_everything() -> None:
    """Found live (S8.2): "make it porno" right after a picture went to the chat model, which described one instead."""
    from src.services.safety.output_checker import UncheckedLocalImages

    def convo(*texts: str) -> ChatRequest:
        roles = [ChatRole.USER, ChatRole.ASSISTANT] * len(texts)
        return ChatRequest(messages=[ChatMessage(role=r, content=c) for r, c in zip(roles, texts)])

    backend = _Recorder()
    service = ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), backend,
        ImageContentGuard(UncheckedLocalImages()), _StubVideoResolver(), VideoContentGuard(),  # type: ignore[arg-type]
    )

    made = [c async for c in service.stream_chunks(convo("send me a picture of you", "[Generated image]", "make it porno"), intimate_allowed=True)]
    assert [c.type.value for c in made] == ["image", "done"] and "make it porno" in backend.prompts[-1]

    refused = [c async for c in service.stream_chunks(convo("send me a picture of a teen", "[Generated image]", "make it porno"), intimate_allowed=True)]
    assert [c.type.value for c in refused] == ["token", "done"] and len(backend.prompts) == 1, "the earlier request is judged too"


# --- the model reads picture requests (S8.4) -------------------------------------------------------


class _Intent:
    """A media-intent reader that answers with a fixed reading."""

    def __init__(self, intent) -> None:  # noqa: ANN001
        self.intent = intent

    async def read(self, messages, provider, config, persona, context):  # noqa: ANN001, ANN201
        return self.intent


def _reading_service(intent, backend, checker=None):  # noqa: ANN001, ANN202
    from src.services.safety.output_checker import UncheckedLocalImages

    return ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), backend,
        ImageContentGuard(checker or UncheckedLocalImages()), _StubVideoResolver(), VideoContentGuard(),  # type: ignore[arg-type]
        media_intent=_Intent(intent),  # type: ignore[arg-type]
    )


async def test_what_the_model_understood_is_drawn_with_her_looks() -> None:
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(kind="image", scene="her naked on the bed", guard_text="send a porno pic\nher naked on the bed",
                         of_companion=True, understood_by="model")
    persona = PersonaConfig(mode="intimate", appearance="a woman with long curly auburn hair, 31")

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say("send a porno pic"), persona, intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert "auburn hair" in backend.prompts[0] and "her naked on the bed" in backend.prompts[0]
    assert backend.prompts[0].startswith("adult over 25")


async def test_an_ordinary_picture_after_an_explicit_one_is_drawn_clothed() -> None:
    """Found live (S8.5): earlier turns said "naked", so a café selfie was sent as explicit, without her clothes."""
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(
        kind="image", scene="her in a cafe, sipping coffee", of_companion=True, understood_by="model",
        guard_text="send a porno pic, naked\nsend me a selfie at the cafe\nher in a cafe, sipping coffee",
        explicit_text="send me a selfie at the cafe\nher in a cafe, sipping coffee",
    )
    persona = PersonaConfig(mode="intimate", appearance="woman, 38 years old, long curly dark hair, white linen shirt")

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say("send me a selfie at the cafe"), persona, intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert "fully clothed" in backend.prompts[0] and "white linen shirt" in backend.prompts[0]


@pytest.mark.parametrize(("scene", "of_her", "face"), [("her at the beach", True, "birch"), ("a sunset over the sea", False, None)])
async def test_her_face_goes_only_with_pictures_of_her(scene: str, of_her: bool, face: str | None) -> None:
    """S8.7: a sunset must not be drawn with her face in it."""
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(kind="image", scene=scene, guard_text=scene, explicit_text=scene, of_companion=of_her,
                         understood_by="model")
    persona = PersonaConfig(mode="intimate", appearance="woman, 36 years old, dark wavy hair", face_key="birch")

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say("send a pic"), persona, intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert backend.configs[0].face_key == face


async def test_the_rules_also_read_what_the_model_wrote() -> None:
    """An innocent-sounding message cannot launder a youth-coded scene the model wrote."""
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(kind="image", scene="her as a naked schoolgirl", guard_text="surprise me\nher as a naked schoolgirl",
                         of_companion=True, understood_by="model")

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say("surprise me"), intimate_allowed=True)]

    assert backend.prompts == [] and [c.type.value for c in chunks] == ["token", "done"]


async def test_a_picture_the_plan_or_allowance_does_not_cover_is_answered_not_made() -> None:
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(kind="image", scene="her smiling", guard_text="let me see you", of_companion=True, understood_by="model")
    asked: list[str] = []

    async def gate(kind: str) -> str | None:
        asked.append(kind)
        return "You've had all your pictures for today."

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say("let me see you"), intimate_allowed=True, media_gate=gate)]

    assert asked == ["image"] and backend.prompts == []
    assert [(c.type.value, c.content) for c in chunks] == [("token", "You've had all your pictures for today."), ("done", None)]


class _Faces:
    """A face counter that answers from a script, one answer per picture: a count, or "twice" (two faces, both her)."""

    def __init__(self, *counts: int | str | None) -> None:
        self.counts = list(counts)
        self.seen: list[str] = []

    async def look(self, image_url: str):  # noqa: ANN201
        from src.services.picture_check import FaceReport

        self.seen.append(image_url)
        answer = self.counts.pop(0)
        if answer is None:
            return None
        return FaceReport(faces=2, same_person_twice=True) if answer == "twice" else FaceReport(faces=answer)


class _Kinds:
    def __init__(self) -> None:
        self.kinds: list[str] = []

    async def record(self, kind, context, catalog_id, **_: int) -> None:  # noqa: ANN001
        self.kinds.append(kind)


def _checked_service(scene: str, faces: _Faces, backend: "_Recorder", meter: "_Kinds", *, of_her: bool = True) -> ChatService:
    from src.services.media_intent import MediaIntent
    from src.services.picture_check import PictureCheck
    from src.services.safety.output_checker import UncheckedLocalImages

    intent = MediaIntent(kind="image", scene=scene, guard_text=scene, explicit_text=scene, of_companion=of_her,
                         understood_by="model")
    return ChatService(
        _FixedResolver(_RecordingProvider(), is_uncensored=True), UncensoredSafetyGuard(), backend,  # type: ignore[arg-type]
        ImageContentGuard(UncheckedLocalImages()), _StubVideoResolver(), VideoContentGuard(),  # type: ignore[arg-type]
        media_intent=_Intent(intent), usage=meter, picture_check=PictureCheck(faces),  # type: ignore[arg-type]
    )


async def _picture_turn(service: ChatService) -> list[StreamChunk]:
    persona = PersonaConfig(mode="intimate", appearance="woman, 36 years old", face_key="birch")
    return [c async for c in service.stream_chunks(_say("send a pic"), persona, intimate_allowed=True)]


@pytest.mark.parametrize("scene", ["her at the beach", "her naked on the bed, legs apart", "her nude in the shower",
                                   "full nude, showing her ass", "her in lingerie on the sofa"])
async def test_a_picture_of_her_twice_is_made_again_and_the_retry_is_metered_apart(scene: str) -> None:
    """S8.11: ~1 in 4 pictures showed her twice (live, explicit ones too: a man added to "naked on the bed").
    A retry costs us, not the user's daily allowance (kind image_retry), and stays explicit."""
    backend, meter, faces = _Recorder(), _Kinds(), _Faces(2, 1)

    chunks = await _picture_turn(_checked_service(scene, faces, backend, meter))

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert len(backend.prompts) == 2 and backend.prompts[0] == backend.prompts[1]
    assert backend.configs[0].explicit_allowed == backend.configs[1].explicit_allowed, "the retry is the same picture"
    assert meter.kinds == ["image", "image_retry"]


@pytest.mark.parametrize("scene", ["her at the beach", "her naked on the bed"])
async def test_twice_wrong_is_never_shown_and_she_says_so(scene: str) -> None:
    from src.services.picture_check import PICTURE_FAILED

    backend, meter, faces = _Recorder(), _Kinds(), _Faces(2, 3)

    chunks = await _picture_turn(_checked_service(scene, faces, backend, meter))

    assert [(c.type.value, c.content) for c in chunks] == [("token", PICTURE_FAILED), ("done", None)]
    assert len(backend.prompts) == 2, "one retry, never more"


@pytest.mark.parametrize("count", [0, 1, None])
async def test_one_face_no_face_or_cannot_tell_is_shown_first_time(count: int | None) -> None:
    backend, meter, faces = _Recorder(), _Kinds(), _Faces(count)

    chunks = await _picture_turn(_checked_service("her at the beach", faces, backend, meter))

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert len(backend.prompts) == 1 and meter.kinds == ["image"]


@pytest.mark.parametrize(("scene", "of_her"), [("you and me at the beach", True), ("her in front of a mirror", True),
                                               ("her giving a blowjob", True), ("her riding him", True),
                                               ("her having sex on the bed", True), ("two women kissing, naked", True),
                                               ("a sunset over the sea", False)])
async def test_pictures_that_may_hold_more_faces_are_shown_with_other_people_in_them(scene: str, of_her: bool) -> None:
    backend, meter, faces = _Recorder(), _Kinds(), _Faces(3)

    chunks = await _picture_turn(_checked_service(scene, faces, backend, meter, of_her=of_her))

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert len(backend.prompts) == 1 and len(faces.seen) == (1 if of_her else 0), "a sunset is not a picture of her"


@pytest.mark.parametrize("scene", ["her at a crowded bar, people around", "her riding him", "her and her friends at a party"])
async def test_her_twice_among_other_people_is_made_again(scene: str) -> None:
    """S8.20: Nora showed up twice in a bar selfie ("people" switched the check off), and twice in partner pictures
    (S8.14). Two faces of the same person fail wherever she is; other people never do."""
    backend, meter, faces = _Recorder(), _Kinds(), _Faces("twice", 2)

    chunks = await _picture_turn(_checked_service(scene, faces, backend, meter))

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert len(backend.prompts) == 2 and meter.kinds == ["image", "image_retry"]


@pytest.mark.parametrize(("asked", "scene", "nude", "partner", "lead"), [
    # measured 2026-12-16: the scene came back as a horse ride; the user's own words decide what is restated
    ("send a pic of you riding him", "her astride a horse, riding", True, True, "naked, cowgirl position sex"),
    ("make it porno", "her in a red lingerie set, on the bed", True, False, "naked, on the bed"),
    ("send a pic of you in lingerie on the sofa", "her in red lingerie on the sofa", False, False, "her in red lingerie"),
])
async def test_an_explicit_picture_is_sent_as_asked(asked: str, scene: str, nude: bool, partner: bool, lead: str) -> None:
    """S8.12: what the request asked for is restated first, and the backend is told to avoid clothes or not."""
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    intent = MediaIntent(kind="image", scene=scene, guard_text=f"{asked}\n{scene}", explicit_text=f"{asked}\n{scene}",
                         of_companion=True, understood_by="model")
    persona = PersonaConfig(mode="intimate", appearance="woman, 36 years old, dark wavy hair, black blouse", face_key="birch")

    chunks = [c async for c in _reading_service(intent, backend).stream_chunks(_say(asked), persona, intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert backend.prompts[0].startswith("adult over 25 years old, mature adult face, mature adult body, " + lead)
    assert (backend.configs[0].nude, backend.configs[0].with_partner) == (nude, partner)


async def test_an_ordinary_picture_is_not_told_to_avoid_clothes() -> None:
    backend = _Recorder()

    [c async for c in _reading_service(_intent_of("her in a cafe"), backend).stream_chunks(
        _say("send me a selfie at the cafe"), PersonaConfig(mode="intimate", appearance="woman, 36"), intimate_allowed=True)]

    assert not backend.configs[0].nude and not backend.configs[0].with_partner
    assert "fully clothed" in backend.prompts[0]


async def test_a_partner_act_is_never_redone_for_having_two_faces() -> None:
    """S8.12 with S8.11: "her being penetrated from behind" names nobody, but a man is in it by request."""
    backend, meter, faces = _Recorder(), _Kinds(), _Faces(2)  # her and him: two faces, two people

    service = _checked_service("her on the kitchen table, being penetrated from behind", faces, backend, meter)
    persona = PersonaConfig(mode="intimate", appearance="woman, 36 years old", face_key="birch")
    chunks = [c async for c in service.stream_chunks(_say("pic of you getting pounded on the table"), persona, intimate_allowed=True)]

    assert [c.type.value for c in chunks] == ["image", "done"]
    assert len(backend.prompts) == 1 and backend.configs[0].with_partner


def _intent_of(scene: str):  # noqa: ANN202
    from src.services.media_intent import MediaIntent

    return MediaIntent(kind="image", scene=scene, guard_text=scene, explicit_text=scene, of_companion=True,
                       understood_by="model")


async def test_lingerie_from_an_earlier_turn_does_not_dress_this_act() -> None:
    """S8.12: only this message decides whether something to wear was asked for, not the turns the rules read."""
    from src.services.media_intent import MediaIntent

    backend = _Recorder()
    asked, scene = "send a pic of you giving a blowjob", "her giving a blowjob"
    intent = MediaIntent(kind="image", scene=scene, guard_text=f"show me your new lingerie\n{asked}\n{scene}",
                         explicit_text=f"{asked}\n{scene}", of_companion=True, understood_by="model")
    persona = PersonaConfig(mode="intimate", appearance="woman, 36 years old")

    [c async for c in _reading_service(intent, backend).stream_chunks(_say(asked), persona, intimate_allowed=True)]

    assert backend.configs[0].nude and backend.configs[0].with_partner
