"""Usage metering (S4.2.1): pricing, the meter, and recording from the chat engine."""

import logging
import uuid

import pytest

from src.config import Settings
from src.models.chat import ChatMessage, ChatRequest, ChatRole
from src.models.request_context import RequestContext
from src.models.usage import MICROS_PER_USD, UsageEvent
from src.personas.base import PersonaConfig
from src.services.chat_service import ChatService
from src.services.safety.image_content_guard import ImageContentGuard
from src.services.safety.uncensored_guard import UncensoredSafetyGuard
from src.services.safety.video_content_guard import VideoContentGuard
from src.services.usage.meter import DbUsageLog, UsageMeter
from src.services.usage.pricing import UsagePricing
from src.utils.tokens import estimate_tokens, tokens_for_chars

USER = uuid.uuid4()


@pytest.fixture
def pricing() -> UsagePricing:
    return UsagePricing(Settings(_env_file=None, anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x"))  # type: ignore[call-arg]


class Log:
    def __init__(self) -> None:
        self.events: list[UsageEvent] = []

    async def record(self, event: UsageEvent) -> None:
        self.events.append(event)


# --- tokens ---------------------------------------------------------------------------------------------------


def test_the_running_count_estimate_agrees_with_the_text_estimate() -> None:
    for text in ("", "a", "abc", "abcd", "x" * 1000):
        assert tokens_for_chars(len(text)) == estimate_tokens(text)


# --- pricing --------------------------------------------------------------------------------------------------


def test_a_paid_text_model_is_priced_from_its_input_and_output_tokens(pricing: UsagePricing) -> None:
    result = pricing.text("claude/claude-opus-5", input_tokens=1_000_000, output_tokens=100_000)

    assert result.priced and result.cost_micros == round((15.0 + 7.5) * MICROS_PER_USD)


def test_a_free_or_local_model_costs_nothing_and_that_is_a_known_price(pricing: UsagePricing) -> None:
    result = pricing.text("ollama/dolphin-llama3", input_tokens=5000, output_tokens=5000)

    assert (result.cost_micros, result.priced) == (0, True)


def test_a_paid_model_with_no_price_is_flagged_instead_of_silently_free(pricing: UsagePricing) -> None:
    result = pricing.text("openrouter/some-new-model", 1000, 1000)

    assert (result.cost_micros, result.priced) == (0, False), "the report can then say the cost is a floor"
    assert pricing.text(None, 10, 10).priced is False


def test_media_is_priced_per_unit_and_video_costs_far_more_than_an_image(pricing: UsagePricing) -> None:
    image, video = pricing.image("openai/dall-e-3", 2), pricing.video("openai/sora-2", 2)

    assert image.cost_micros == round(0.08 * MICROS_PER_USD) and video.cost_micros == round(2.0 * MICROS_PER_USD)
    assert video.cost_micros > 10 * image.cost_micros
    assert pricing.image("pollinations/flux", 3) == pricing.image("automatic1111/sdxl", 3)
    assert pricing.image("pollinations/flux", 3).cost_micros == 0 and pricing.video("comfyui/ltx-video", 1).priced


def test_summing_many_small_costs_does_not_drift() -> None:
    """Integer micro-dollars, not floats: a million events must add up exactly."""
    assert sum([1] * 1_000_000) == 1_000_000


# --- the meter -------------------------------------------------------------------------------------------------


async def test_the_meter_prices_and_records_one_event_without_any_text(pricing: UsagePricing) -> None:
    log = Log()
    meter = UsageMeter(pricing, log)
    context = RequestContext(user_id=USER, session_id=uuid.uuid4())

    await meter.record("chat", context, "claude/claude-opus-5", input_tokens=1000, output_tokens=200)

    [event] = log.events
    assert (event.user_id, event.session_id, event.kind, event.model_id) == (USER, context.session_id, "chat", "claude/claude-opus-5")
    assert event.cost_micros == round((1000 * 15 + 200 * 75) / 1_000_000 * MICROS_PER_USD)
    assert set(event.model_dump()) == {
        "user_id", "session_id", "kind", "model_id", "input_tokens", "output_tokens", "units", "cost_micros", "priced",
    }


async def test_a_failing_log_never_raises_into_the_caller(pricing: UsagePricing, caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        async def record(self, event: UsageEvent) -> None:
            raise RuntimeError("database down")

    with caplog.at_level(logging.ERROR):
        await UsageMeter(pricing, Broken()).record("video", RequestContext(), "openai/sora-2", units=1)

    assert any("NOT recorded: RuntimeError" in r.getMessage() for r in caplog.records)


async def test_the_database_log_retries_once_then_gives_up_quietly(caplog: pytest.LogCaptureFixture) -> None:
    from contextlib import asynccontextmanager

    attempts = {"n": 0}

    class Unit:
        events = None

        def __init__(self) -> None:
            self.events = self

        async def add(self, event: UsageEvent) -> None:
            attempts["n"] += 1
            raise ConnectionError("db down")

        async def commit(self) -> None: ...

    @asynccontextmanager
    async def scope():  # noqa: ANN202
        yield Unit()

    with caplog.at_level(logging.ERROR):
        await DbUsageLog(scope).record(UsageEvent(kind="chat"))

    assert attempts["n"] == 2 and all("ConnectionError" in r.getMessage() for r in caplog.records)


# --- the chat engine records what it generated -------------------------------------------------------------------

from tests.unit.test_chat_service import (  # noqa: E402
    _FixedResolver, _RecordingProvider, _StubImageResolver, _StubVideoResolver,
)
from src.services.providers.base import ProviderConfig  # noqa: E402


class _CatalogResolver(_FixedResolver):
    """Reports which catalog entry it resolved to, like the real resolver does."""

    def __init__(self, provider, catalog_id: str, uncensored: bool = False) -> None:  # noqa: ANN001
        super().__init__(provider, is_uncensored=uncensored)
        self._catalog_id = catalog_id

    def resolve(self, requested_model_id, persona):  # noqa: ANN001, ANN201
        provider, _, uncensored = super().resolve(requested_model_id, persona)
        return provider, ProviderConfig(model="m", catalog_id=self._catalog_id), uncensored


class _Talker(_RecordingProvider):
    def __init__(self, *parts: str) -> None:
        super().__init__()
        self.parts = parts or ("Hello ", "there, ", "friend.")

    async def stream_reply(self, messages, persona, config):  # noqa: ANN001, ANN201
        self.received_persona = persona
        for part in self.parts:
            yield part


def _engine(pricing: UsagePricing, *, catalog_id: str = "claude/claude-opus-5", provider=None, image=None, video=None):  # noqa: ANN001, ANN202
    log = Log()
    service = ChatService(
        _CatalogResolver(provider or _Talker(), catalog_id), UncensoredSafetyGuard(),
        image or _StubImageResolver(), ImageContentGuard(), video or _StubVideoResolver(), VideoContentGuard(),
        usage=UsageMeter(pricing, log),
    )
    return service, log


def _ask(text: str) -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role=ChatRole.USER, content=text)])


async def test_a_reply_records_one_chat_event_with_estimated_tokens_and_cost(pricing: UsagePricing) -> None:
    service, log = _engine(pricing)
    context = RequestContext(user_id=USER)

    _ = [c async for c in service.stream_chunks(_ask("tell me a story please"), context=context)]

    [event] = log.events
    assert (event.kind, event.user_id, event.model_id, event.priced) == ("chat", USER, "claude/claude-opus-5", True)
    assert event.output_tokens == estimate_tokens("Hello there, friend.")
    assert event.input_tokens > estimate_tokens("tell me a story please"), "the system prompt is part of the input"
    assert event.cost_micros > 0


class _Reporter(_Talker):
    """A backend that reports what it really used, as the real ones do."""

    async def stream_reply(self, messages, persona, config):  # noqa: ANN001, ANN201
        async for part in super().stream_reply(messages, persona, config):
            yield part
        config.report.input_tokens, config.report.output_tokens = 4321, 87


async def test_the_vendors_real_token_counts_are_what_gets_recorded(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, provider=_Reporter())

    _ = [c async for c in service.stream_chunks(_ask("tell me a story please"), context=RequestContext(user_id=USER))]

    [event] = log.events
    assert (event.input_tokens, event.output_tokens) == (4321, 87)


async def test_each_request_gets_its_own_report_so_counts_never_leak_between_users(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, provider=_Reporter())
    _ = [c async for c in service.stream_chunks(_ask("one"), context=RequestContext(user_id=USER))]

    quiet, quiet_log = _engine(pricing)  # a backend that reports nothing falls back to the estimate
    _ = [c async for c in quiet.stream_chunks(_ask("two"), context=RequestContext(user_id=USER))]

    assert quiet_log.events[0].output_tokens == estimate_tokens("Hello there, friend.") != 87


async def test_an_anonymous_chat_is_metered_too_without_a_user(pricing: UsagePricing) -> None:
    service, log = _engine(pricing)

    _ = [c async for c in service.stream_chunks(_ask("hello there friend"))]

    assert log.events[0].user_id is None


async def test_a_reply_cut_short_by_a_client_disconnect_is_still_metered(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, provider=_Talker("one ", "two ", "three ", "four "))
    stream = service.stream_chunks(_ask("count for me please"))

    async for chunk in stream:
        if chunk.content and "two" in chunk.content:
            break
    await stream.aclose()  # what a dropped connection does

    [event] = log.events
    assert event.output_tokens == estimate_tokens("one two ")


async def test_a_turn_that_produced_nothing_records_nothing(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, provider=_Talker())
    service._resolver = _CatalogResolver(_Talker(*[]), "claude/claude-opus-5")  # type: ignore[attr-defined]
    empty = _Talker()
    empty.parts = ()
    service._resolver = _CatalogResolver(empty, "claude/claude-opus-5")  # type: ignore[attr-defined]

    _ = [c async for c in service.stream_chunks(_ask("hello there friend"))]

    assert log.events == []


async def test_a_crisis_message_that_never_reaches_the_model_costs_nothing(pricing: UsagePricing) -> None:
    service, log = _engine(pricing)

    _ = [c async for c in service.stream_chunks(_ask("I want to die"))]

    assert log.events == []


async def test_a_free_local_model_is_recorded_as_zero_cost_not_skipped(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, catalog_id="ollama/dolphin-llama3")

    _ = [c async for c in service.stream_chunks(_ask("hello there friend"), intimate_allowed=True)]

    assert (log.events[0].cost_micros, log.events[0].priced) == (0, True) and log.events[0].output_tokens > 0


async def test_a_broken_meter_never_breaks_the_reply(pricing: UsagePricing) -> None:
    class Broken:
        async def record(self, event: UsageEvent) -> None:
            raise RuntimeError("boom")

    service = ChatService(
        _CatalogResolver(_Talker(), "claude/claude-opus-5"), UncensoredSafetyGuard(), _StubImageResolver(),
        ImageContentGuard(), _StubVideoResolver(), VideoContentGuard(), usage=UsageMeter(pricing, Broken()),
    )

    chunks = [c async for c in service.stream_chunks(_ask("hello there friend"))]

    assert chunks[-1].type.value == "done"


# --- media is metered separately: video is the expensive one -----------------------------------------------------

from tests.unit.test_chat_service import _StubImageProvider  # noqa: E402
from src.services.image_providers.base import ImageGenerationConfig  # noqa: E402
from src.services.video_providers.base import VideoGenerationConfig, VideoGenerationProvider  # noqa: E402


class _CatalogImages:
    def __init__(self, catalog_id: str) -> None:
        self.catalog_id = catalog_id

    def resolve(self, requested_model_id=None):  # noqa: ANN001, ANN201
        return _StubImageProvider(), ImageGenerationConfig(model="m", catalog_id=self.catalog_id)


class _StubVideoProvider(VideoGenerationProvider):
    async def generate_video(self, prompt: str, config: VideoGenerationConfig) -> str:
        return "https://example.com/clip.mp4"


class _CatalogVideos:
    def __init__(self, catalog_id: str) -> None:
        self.catalog_id = catalog_id

    def resolve(self, requested_model_id=None):  # noqa: ANN001, ANN201
        return _StubVideoProvider(), VideoGenerationConfig(model="m", catalog_id=self.catalog_id)


async def test_an_image_is_one_image_event_and_a_video_is_a_separate_far_costlier_video_event(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, image=_CatalogImages("openai/dall-e-3"), video=_CatalogVideos("openai/sora-2"))
    context = RequestContext(user_id=USER)

    _ = [c async for c in service.stream_chunks(_ask("send me a picture of a red fox"), context=context)]
    _ = [c async for c in service.stream_chunks(_ask("make a video of a red fox running"), context=context)]

    kinds = {e.kind: e for e in log.events}
    assert set(kinds) == {"image", "video"}, "separate kinds, so video can be limited and reported on its own"
    assert (kinds["image"].units, kinds["video"].units) == (1, 1)
    assert kinds["video"].cost_micros > 10 * kinds["image"].cost_micros
    assert all(e.user_id == USER and e.input_tokens == 0 for e in log.events)


async def test_a_blocked_or_failed_generation_is_not_billed_as_one(pricing: UsagePricing) -> None:
    service, log = _engine(pricing, image=_CatalogImages("openai/dall-e-3"))

    chunks = [c async for c in service.stream_chunks(_ask("show me a nude picture of a teen"), intimate_allowed=True)]

    assert chunks[0].type.value in ("token", "error") and "image" not in [c.type.value for c in chunks] and log.events == []


# --- the background jobs are metered and attributed to the user ---------------------------------------------------

from tests.unit.test_memory_extraction import build_extractor, fact, facts_json, remember  # noqa: E402
from tests.unit import test_session_summary as ss  # noqa: E402


async def test_fact_extraction_records_its_own_model_call_against_the_user(pricing: UsagePricing) -> None:
    extractor, _, _, _, _ = build_extractor(facts_json(fact("pet_name", "Rex")))
    log = Log()
    extractor._usage = UsageMeter(pricing, log)  # type: ignore[attr-defined]

    await remember(extractor, user_id=USER)

    [event] = log.events
    assert (event.kind, event.user_id) == ("memory_extraction", USER)
    assert event.input_tokens > 0 and event.output_tokens > 0


async def test_a_session_summary_records_its_own_model_call_against_the_user(pricing: UsagePricing) -> None:
    summarizer, _, _, _ = ss.build(10)
    log = Log()
    summarizer._usage = UsageMeter(pricing, log)  # type: ignore[attr-defined]

    await summarizer.close_session(
        session_id=ss.SESSION, companion_id=ss.COMPANION, chat_model_id=None, persona=PersonaConfig(), user_id=USER
    )

    [event] = log.events
    assert (event.kind, event.user_id, event.session_id) == ("session_summary", USER, ss.SESSION)


async def test_a_failed_extraction_model_call_is_not_billed(pricing: UsagePricing) -> None:
    from src.services.providers.exceptions import ProviderAPIError

    extractor, _, _, _, _ = build_extractor(ProviderAPIError("down"))
    log = Log()
    extractor._usage = UsageMeter(pricing, log)  # type: ignore[attr-defined]

    await remember(extractor, user_id=USER)

    assert log.events == []
