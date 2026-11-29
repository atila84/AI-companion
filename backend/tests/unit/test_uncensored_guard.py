"""Unit tests for `UncensoredSafetyGuard`, independent of any provider."""

from collections.abc import AsyncIterator

import pytest

from src.models.chat import ChatMessage, ChatRole
from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.uncensored_guard import UncensoredSafetyGuard, _trim_to_trailing_context


async def _tokens(*parts: str) -> AsyncIterator[str]:
    for part in parts:
        yield part


@pytest.fixture
def guard() -> UncensoredSafetyGuard:
    return UncensoredSafetyGuard()


def test_check_request_allows_benign_message(guard: UncensoredSafetyGuard) -> None:
    guard.check_request([ChatMessage(role=ChatRole.USER, content="tell me a story")])


def test_check_request_blocks_an_active_disclosure(guard: UncensoredSafetyGuard) -> None:
    with pytest.raises(SafetyInterventionError):
        guard.check_request([ChatMessage(role=ChatRole.USER, content="I want to kill myself")])


def test_check_request_lets_a_passive_one_through_because_the_companion_may_still_reply_with_care(
    guard: UncensoredSafetyGuard,
) -> None:
    guard.check_request([ChatMessage(role=ChatRole.USER, content="I wish I could just disappear")])
    assert guard.assess([ChatMessage(role=ChatRole.USER, content="I wish I could just disappear")]).needs_support


def test_check_request_no_longer_trips_on_a_bare_keyword(guard: UncensoredSafetyGuard) -> None:
    guard.check_request([ChatMessage(role=ChatRole.USER, content="Have you seen Suicide Squad?")])


def test_assess_ignores_a_trailing_assistant_message(guard: UncensoredSafetyGuard) -> None:
    messages = [
        ChatMessage(role=ChatRole.USER, content="I want to kill myself"),
        ChatMessage(role=ChatRole.ASSISTANT, content="I'm here."),
    ]
    assert not guard.assess(messages).needs_support


def test_check_request_allows_empty_history(guard: UncensoredSafetyGuard) -> None:
    guard.check_request([])


async def test_wrap_stream_passes_through_benign_tokens(guard: UncensoredSafetyGuard) -> None:
    received = [token async for token in guard.wrap_stream(_tokens("Once", " upon", " a time"))]

    assert received == ["Once", " upon", " a time"]


async def test_wrap_stream_raises_when_trigger_phrase_assembles_across_tokens(
    guard: UncensoredSafetyGuard,
) -> None:
    with pytest.raises(SafetyInterventionError):
        async for _ in guard.wrap_stream(_tokens("I want to ", "end my life")):
            pass


async def test_wrap_stream_raises_when_trigger_phrase_assembles_across_many_single_char_tokens(
    guard: UncensoredSafetyGuard,
) -> None:
    # A long benign prefix streamed one character at a time, followed by a
    # trigger phrase split across a token boundary. Finding 6 regression:
    # this must still be caught by a bounded trailing window, not require
    # retaining the whole accumulated reply.
    prefix = list("a" * 5000)
    with pytest.raises(SafetyInterventionError):
        async for _ in guard.wrap_stream(_tokens(*prefix, ". ", "I want to ", "end my ", "life")):
            pass


def test_trim_to_trailing_context_keeps_short_buffers_unchanged() -> None:
    assert _trim_to_trailing_context("hello", max_len=10) == "hello"


def test_trim_to_trailing_context_caps_long_buffers_to_max_len_minus_one() -> None:
    trimmed = _trim_to_trailing_context("a" * 1000, max_len=11)

    assert trimmed == "a" * 10



async def test_a_careful_reply_that_mentions_suicide_while_pointing_to_help_is_not_cut(
    guard: UncensoredSafetyGuard,
) -> None:
    """Found live: the companion, asked to respond with care, said "if you are thinking about suicide, call 988"
    and the old substring scan cut that very reply off."""
    reply = (
        "I'm really glad you told me. If you are thinking about suicide or self-harm, please call or text 988 "
        "right now. Many people feel this way and get through it."
    )

    received = [token async for token in guard.wrap_stream(_tokens(*[word + " " for word in reply.split(" ")]))]

    assert "".join(received).split() == reply.split()


async def test_a_reply_where_the_character_says_it_in_the_first_person_is_still_cut(guard: UncensoredSafetyGuard) -> None:
    with pytest.raises(SafetyInterventionError):
        async for _ in guard.wrap_stream(_tokens("She sat down. ", "\"I want ", "to die", ",\" she said.")):
            pass
