"""Unit tests for `OpenAICompatibleProvider` (exercised via `OpenRouterProvider`).

The `openai` SDK client is always faked — no real network call, no real API
key needed. `OpenAIProvider`/`OllamaProvider` share the same base class and
are covered by these same code paths.
"""

from collections.abc import AsyncIterator
from types import SimpleNamespace

import openai
import pytest

from src.models.chat import ChatMessage, ChatRole
from src.personas.base import PersonaConfig
from src.services.providers.base import ProviderConfig
from src.services.providers.exceptions import ProviderAPIError
from src.services.providers.openrouter_provider import OpenRouterProvider


def _chunk(content: str | None) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))], usage=None)


def _usage_chunk() -> SimpleNamespace:
    """The closing chunk of a real stream: usage, and no choices."""
    return SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=210, completion_tokens=33))


class _FakeChatCompletionStream:
    with_usage = True

    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens

    def __aiter__(self) -> AsyncIterator[SimpleNamespace]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[SimpleNamespace]:
        for token in self._tokens:
            yield _chunk(token)
        if self.with_usage:
            yield _usage_chunk()


class _FakeCompletions:
    def __init__(self, tokens: list[str] | None = None, error: Exception | None = None) -> None:
        self._tokens = tokens or []
        self._error = error

    async def create(self, **kwargs: object) -> _FakeChatCompletionStream:
        if self._error is not None:
            raise self._error
        return _FakeChatCompletionStream(self._tokens)


class _FakeChat:
    def __init__(self, completions: _FakeCompletions) -> None:
        self.completions = completions


class _FakeAsyncOpenAI:
    def __init__(self, completions: _FakeCompletions) -> None:
        self.chat = _FakeChat(completions)


@pytest.fixture
def messages() -> list[ChatMessage]:
    return [ChatMessage(role=ChatRole.USER, content="hello")]


@pytest.fixture
def persona() -> PersonaConfig:
    return PersonaConfig()


@pytest.fixture
def provider_config() -> ProviderConfig:
    return ProviderConfig(model="cognitivecomputations/dolphin-mixtral-8x22b")


async def test_stream_reply_yields_tokens_in_order(
    messages: list[ChatMessage], persona: PersonaConfig, provider_config: ProviderConfig
) -> None:
    fake_client = _FakeAsyncOpenAI(_FakeCompletions(tokens=["Hello", " ", "world"]))
    provider = OpenRouterProvider(fake_client)  # type: ignore[arg-type]

    received = [token async for token in provider.stream_reply(messages, persona, provider_config)]

    assert received == ["Hello", " ", "world"]


async def test_the_vendors_own_token_counts_are_reported_and_the_closing_chunk_is_not_text(
    messages: list[ChatMessage], persona: PersonaConfig, provider_config: ProviderConfig
) -> None:
    provider = OpenRouterProvider(_FakeAsyncOpenAI(_FakeCompletions(tokens=["Hi"])))  # type: ignore[arg-type]

    received = [t async for t in provider.stream_reply(messages, persona, provider_config)]

    assert received == ["Hi"]
    assert (provider_config.report.input_tokens, provider_config.report.output_tokens) == (210, 33)


async def test_a_vendor_that_reports_nothing_leaves_the_counts_empty_for_the_estimate(
    messages: list[ChatMessage], persona: PersonaConfig, provider_config: ProviderConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_FakeChatCompletionStream, "with_usage", False)
    provider = OpenRouterProvider(_FakeAsyncOpenAI(_FakeCompletions(tokens=["Hi"])))  # type: ignore[arg-type]

    _ = [t async for t in provider.stream_reply(messages, persona, provider_config)]

    assert provider_config.report.input_tokens is None and provider_config.report.output_tokens is None


async def test_stream_reply_skips_empty_deltas(
    messages: list[ChatMessage], persona: PersonaConfig, provider_config: ProviderConfig
) -> None:
    fake_client = _FakeAsyncOpenAI(_FakeCompletions(tokens=["Hello", None, "world"]))  # type: ignore[list-item]
    provider = OpenRouterProvider(fake_client)  # type: ignore[arg-type]

    received = [token async for token in provider.stream_reply(messages, persona, provider_config)]

    assert received == ["Hello", "world"]


async def test_stream_reply_wraps_api_error(
    messages: list[ChatMessage], persona: PersonaConfig, provider_config: ProviderConfig
) -> None:
    api_error = openai.APIError("boom", request=SimpleNamespace(), body=None)
    fake_client = _FakeAsyncOpenAI(_FakeCompletions(error=api_error))
    provider = OpenRouterProvider(fake_client)  # type: ignore[arg-type]

    with pytest.raises(ProviderAPIError):
        async for _ in provider.stream_reply(messages, persona, provider_config):
            pass
