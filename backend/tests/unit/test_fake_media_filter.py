"""The safety net for replies that pretend to send a picture (S8.1)."""

from collections.abc import AsyncIterator

import pytest

from src.services.fake_media_filter import MAX_HOLD, remove_fake_media, strip_fake_media


async def stream(*tokens: str) -> AsyncIterator[str]:
    for token in tokens:
        yield token


async def collect(*tokens: str) -> str:
    return "".join([t async for t in strip_fake_media(stream(*tokens))])


SCREENSHOT = (
    "How about an image of Cammy adjusting her lacy bra?\n\n"
    "[Generated image: A picture of a sultry, half-turned Cammy adjusting her lacy bra]\n\n"
    "I'm here for your desires."
)


async def test_the_reply_from_the_screenshot_loses_its_fake_picture() -> None:
    """AC (S8.1): no reply contains a bracketed fake image, however the tokens are split."""
    expected = "How about an image of Cammy adjusting her lacy bra?\n\nI'm here for your desires."
    assert await collect(SCREENSHOT) == expected
    assert await collect(*SCREENSHOT) == expected, "one character per token"
    assert await collect(*[SCREENSHOT[i : i + 7] for i in range(0, len(SCREENSHOT), 7)]) == expected


@pytest.mark.parametrize(
    "fake",
    ["[Generated image]", "[Image: me at the beach]", "[Attached photo]", "[sends you a selfie]", "[Picture of us]", "[video: dancing]"],
)
async def test_fake_pictures_in_any_wording_are_removed(fake: str) -> None:
    assert await collect("Here ", fake, " you go") == "Here  you go"


@pytest.mark.parametrize("text", ["[laughs] okay", "see note [1]", "a [b] c", "arrays like x[0] and [a, b]"])
async def test_ordinary_brackets_are_kept(text: str) -> None:
    assert await collect(*text) == text


async def test_an_unclosed_bracket_is_never_held_back_for_long() -> None:
    long = "[" + "x" * (MAX_HOLD + 10)
    chunks = [c async for c in strip_fake_media(stream(*long))]
    assert "".join(chunks) == long
    assert len(chunks) > 1, "released once it is too long to be a short span, not only at the end"
    assert await collect("[an aside\n", "more") == "[an aside\nmore"
    assert await collect("trailing [unclosed") == "trailing [unclosed"


def test_finished_text_is_cleaned_the_same_way() -> None:
    assert remove_fake_media(SCREENSHOT) == "How about an image of Cammy adjusting her lacy bra?\n\nI'm here for your desires."


async def test_a_long_fake_description_from_the_live_chat_is_removed() -> None:
    """Found live (S8.4): a 330-character "[Generated image description: ...]" outran the old 200-character limit."""
    fake = (
        "[Generated image description: From behind, Cammy has a round, firm rear - the kind that would make anyone's "
        "heartbeat quicken. She's standing with her feet slightly apart and looking over one shoulder, giving a coy "
        "smile while leaving everything else to the imagination.]"
    )
    assert len(fake) > 240
    assert await collect("Mmm. ", *fake, " Like it?") == "Mmm.  Like it?"
