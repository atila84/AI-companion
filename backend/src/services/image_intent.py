"""Detects whether a chat message is asking for a generated image.

There is deliberately no explicit "generate image" button or endpoint (see
the image-generation plan) — the backend infers intent from the message text
itself. This is a keyword/regex placeholder in the same spirit as
`services/safety/uncensored_guard.py`: a small, easy-to-extend trigger list
standing in for a future intent classifier, not a complete natural-language
understanding of every possible phrasing.
"""

import re
from typing import Final

from pydantic import BaseModel, Field

from src.models.chat import ChatMessage, ChatRole

#: What the frontend sends in place of an image turn's (empty) text — see
#: `frontend/src/components/ChatWindow.tsx`. It is the only signal the backend
#: has that the previous assistant turn was an image, so the two must agree.
IMAGE_PLACEHOLDER: Final[str] = "[Generated image]"

_IMAGE_NOUN = r"(?:images?|pictures?|photos?|pics?|selfies?|nudes)"
# Plural "nudes" only: singular "nude" is an adjective ("a nude picture") and
# must stay in the extracted prompt rather than be consumed as the trigger noun.

_TRIGGER_PATTERNS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:draw|sketch)(?: me)?\b\s*(.*)",
        # Verb followed by the image noun somewhere later in the same
        # sentence (bounded by [^.!?\n]) — any adjectives/articles/nothing
        # may sit in between, e.g. "generate porno picture", "generate an
        # image of", "show me a picture".
        rf"\bgenerate(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        rf"\bcreate(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        rf"\bmake(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        rf"\bsend(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        rf"\bshow(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        rf"\bgive(?:\s+me)?\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
        # "I want to see a picture", "can I see a photo of you". Bare "see"/"get"
        # are deliberately not triggers: "I see the picture" / "I get the picture"
        # are ordinary sentences.
        rf"\b(?:let me see|i want to see|can i see|could i see)\b[^.!?\n]*?\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(.*)",
    )
)

#: A short message asking for the same kind of image again. Must match the
#: whole message, so "another one" repeats but "another reason to love you" does not.
_FOLLOWUP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:(?:send|show|give|make|generate|draw|create)(?:\s+me)?\s+)?"
    r"(?:another(?:\s+(?:one|image|picture|photo|pic))?|one more|more|again|a\s+new\s+one|a\s+different\s+one|next(?:\s+one)?)"
    r"(?:\s+(?:please|pls))?\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def detect_image_prompt(text: str) -> str | None:
    """Detect image-generation intent in a chat message and extract its prompt.

    Args:
        text: The chat message to inspect.

    Returns:
        The extracted image prompt if `text` matches a trigger phrase (the
        text after the trigger, or the full message if the trigger leaves
        nothing usable after it), or `None` if no image intent is detected.
    """
    for pattern in _TRIGGER_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        remainder = match.group(1).strip(" .!?")
        return remainder if remainder else text.strip()
    return None


class ImageFollowup(BaseModel):
    """A bare "another one" resolved against the image request before it.

    Attributes:
        prompt: What to generate: the earlier request's image prompt.
        guard_text: What the content guard must see: the earlier request *and*
            the follow-up. Checking only "another one" would let the earlier
            request's explicit terms (and the hard exclusions) go unexamined.
    """

    prompt: str = Field(min_length=1)
    guard_text: str = Field(min_length=1)


def detect_image_followup(messages: list[ChatMessage]) -> ImageFollowup | None:
    """Resolve "another one" / "again" into a repeat of the previous image request.

    Only fires when the turn before the latest message was an image, so "more"
    in ordinary conversation is left alone.

    Args:
        messages: The full conversation, oldest first, ending with the newest user message.

    Returns:
        The repeated request, or `None` if the latest message is not a bare
        follow-up to an image turn.
    """
    if len(messages) < 3:
        return None
    request, image_turn, latest = messages[-3], messages[-2], messages[-1]
    if (
        latest.role != ChatRole.USER
        or image_turn.role != ChatRole.ASSISTANT
        or image_turn.content.strip() != IMAGE_PLACEHOLDER
        or request.role != ChatRole.USER
        or _FOLLOWUP_PATTERN.match(latest.content) is None
    ):
        return None
    # The earlier request may itself have been a follow-up we resolved; that is
    # fine, since its own text still carries the descriptors to repeat.
    prompt = detect_image_prompt(request.content) or request.content.strip()
    return ImageFollowup(prompt=prompt, guard_text=f"{request.content}\n{latest.content}")
