"""Unit tests for chat session request validation (S1.3.2)."""

import pytest
from pydantic import ValidationError

from src.models.chat_session import DEFAULT_TITLE, CreateChatSessionRequest, RenameChatSessionRequest


def test_create_defaults_the_title() -> None:
    assert CreateChatSessionRequest().title == DEFAULT_TITLE


def test_titles_are_trimmed_and_inner_whitespace_collapsed() -> None:
    assert RenameChatSessionRequest(title="  Beach \n  scene  ").title == "Beach scene"


@pytest.mark.parametrize("title", ["", "   ", "\n\t"])
def test_blank_titles_are_rejected(title: str) -> None:
    with pytest.raises(ValidationError):
        RenameChatSessionRequest(title=title)
    with pytest.raises(ValidationError):
        CreateChatSessionRequest(title=title)


def test_title_length_boundary() -> None:
    assert len(RenameChatSessionRequest(title="x" * 120).title) == 120
    with pytest.raises(ValidationError):
        RenameChatSessionRequest(title="x" * 121)
