"""Remove text in which the model pretends to send a picture (S8.1).

Pictures and videos are made by the app, never by the chat model; the system prompt says so
(`personas/base.py::MEDIA_CAPABILITY_NOTE`), which took the measured rate to zero on dolphin-llama3. This is the
safety net for a model that does it anyway: a short bracketed span that talks about a picture
("[Generated image: Cammy smiling]", "[Attached photo]") is dropped from the reply before anyone sees or stores it.
Ordinary brackets ("[laughs]", "[1]") are left alone.

It works on a token stream, so it holds back text from an unclosed `[` until it closes, a line ends, or
`MAX_HOLD` characters pass (700: a live fake "[Generated image description: ...]" ran to 330); the reply is never delayed beyond that.
"""

import re
from collections.abc import AsyncIterator
from typing import Final

#: Longest bracketed span that is held back to see whether it is a fake picture.
MAX_HOLD: Final[int] = 700
_FAKE: Final[re.Pattern[str]] = re.compile(
    r"\[[^\[\]\n]{0,200}?\b(?:generated|image|images|picture|pictures|photo|photos|pic|pics|selfie|selfies|video|"
    r"videos|attach\w*|sends? (?:a|an|you))\b[^\[\]\n]{0,600}?\]",
    re.IGNORECASE,
)
_BLANK_RUN: Final[re.Pattern[str]] = re.compile(r"\n{3,}")


def remove_fake_media(text: str) -> str:
    """Drop every complete fake-picture span from a finished piece of text."""
    return _BLANK_RUN.sub("\n\n", _FAKE.sub("", text))


def _split(held: str) -> tuple[str, str]:
    """Return (text safe to release now, text to keep holding)."""
    held = _FAKE.sub("", held)
    start = held.rfind("[")
    if start == -1 or "]" in held[start:]:
        return held, ""
    pending = held[start:]
    if "\n" in pending or len(pending) > MAX_HOLD:
        return held, ""  # not a short bracketed span: nothing to wait for
    return held[:start], pending


async def strip_fake_media(tokens: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield the reply with fake-picture spans removed.

    Args:
        tokens: The model's reply, as streamed.

    Yields:
        The same text in possibly different chunks, minus the spans. Empty chunks are never yielded.
    """
    held = ""
    async for token in tokens:
        ready, held = _split(held + token)
        # Line breaks at the end wait for the next text, so the blank lines around a removed span can be merged.
        kept = ready.rstrip("\n")
        held = ready[len(kept):] + held
        ready = _BLANK_RUN.sub("\n\n", kept)
        if ready:
            yield ready
    rest = remove_fake_media(held)
    if rest:
        yield rest
