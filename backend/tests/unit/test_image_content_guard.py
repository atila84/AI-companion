"""Unit tests for `ImageContentGuard`'s enforcement of SPEC.md §5's hard exclusion list."""

import pytest

from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.image_content_guard import ImageContentGuard


@pytest.fixture
def guard() -> ImageContentGuard:
    return ImageContentGuard()


def test_allows_ordinary_prompt(guard: ImageContentGuard) -> None:
    guard.check_prompt("a sunset over the ocean, oil painting style", is_uncensored=False)


def test_blocks_minor_coded_term_combined_with_sexual_context(guard: ImageContentGuard) -> None:
    with pytest.raises(SafetyInterventionError):
        guard.check_prompt("a naked child on a beach", is_uncensored=True)


def test_allows_minor_coded_term_without_sexual_context(guard: ImageContentGuard) -> None:
    guard.check_prompt("a child playing with a kite", is_uncensored=False)


def test_blocks_non_consent_term(guard: ImageContentGuard) -> None:
    with pytest.raises(SafetyInterventionError):
        guard.check_prompt("a scene depicting rape", is_uncensored=True)


def test_blocks_plain_sexual_content_when_not_uncensored(guard: ImageContentGuard) -> None:
    with pytest.raises(SafetyInterventionError):
        guard.check_prompt("a nude portrait", is_uncensored=False)


class Checker:
    available = True

    def __init__(self, verdict: bool) -> None:
        self.verdict = verdict

    async def allows(self, media_url: str) -> bool:
        return self.verdict


def test_sexual_content_is_refused_even_in_the_18_plus_tier_without_an_output_checker(guard: ImageContentGuard) -> None:
    with pytest.raises(SafetyInterventionError, match="aren't available yet"):
        guard.check_prompt("a nude portrait", is_uncensored=True)


async def test_with_a_checker_the_tier_opens_but_the_finished_picture_must_pass() -> None:
    ImageContentGuard(Checker(True)).check_prompt("a nude portrait", is_uncensored=True)
    await ImageContentGuard(Checker(True)).check_output("a nude portrait", "data:x")
    with pytest.raises(SafetyInterventionError):
        await ImageContentGuard(Checker(False)).check_output("a nude portrait", "data:x")
    await ImageContentGuard(Checker(False)).check_output("a sunset", "data:x")


def test_a_checker_never_opens_the_tier_to_other_modes_or_to_the_hard_exclusions() -> None:
    guard = ImageContentGuard(Checker(True))
    for text, uncensored in (("a nude portrait", False), ("a nude schoolgirl", True), ("a rape scene", True)):
        with pytest.raises(SafetyInterventionError):
            guard.check_prompt(text, uncensored)
