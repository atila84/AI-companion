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

from src.models.chat import IMAGE_PLACEHOLDER, ChatMessage, ChatRole


_IMAGE_NOUN = r"(?:images?|pictures?|photos?|pics?|selfies?|nudes)"
# Plural "nudes" only: singular "nude" is an adjective ("a nude picture") and
# must stay in the extracted prompt rather than be consumed as the trigger noun.

# Verb, optional "me", then (somewhere later in the same sentence, bounded by
# [^.!?\n]) the image noun. `mid` captures what sits between verb and noun, which
# is where descriptors live ("send me a *nude* picture of ..."); `rest` is what
# follows the noun.
_VERBS = r"generate|create|make|send|show|give"
#: Shared with `video_intent.py`: how people say they want one, and what may describe it.
WANTING = (
    r"i(?:\s+(?:really\s+)?(?:want|need|wanna|would\s+(?:like|love))|'d\s+(?:like|love))"
    r"|(?:can|could|may)\s+(?:i|you)\s+(?:have|get|take)|take"
)
#: A word that may describe the picture ("a sexy", "another cute"), but not one that makes the sentence about a picture.
DESCRIPTOR = r"(?!(?:to|about|the|this|that|those|these|at|look|it|for|with|in)\b)[\w'-]+"
_VERB_PATTERNS: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:{_VERBS})(?:\s+me)?\b(?P<mid>[^.!?\n]*?)\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(?P<rest>.*)",
        # "I want to see a picture", "can I see a photo of you". Bare "see"/"get"
        # are deliberately not triggers: "I see the picture" / "I get the picture"
        # are ordinary sentences.
        rf"\b(?:let me see|i want to see|can i see|could i see)\b(?P<mid>[^.!?\n]*?)\b{_IMAGE_NOUN}\b(?:\s+of\s*)?(?P<rest>.*)",
        # Wanting or taking one (S8.1): "i want a sexy pic from you", "can I have a selfie", "take a photo of yourself".
        # Only a few descriptor words may sit before the noun, and never ones that turn it into talk *about* a
        # picture ("I want to talk about the picture", "take a look at this picture").
        rf"\b(?:{WANTING})\b(?P<mid>(?:\s+{DESCRIPTOR}){{0,4}}?)\s+{_IMAGE_NOUN}\b(?:\s+(?:of|from)\s*)?(?P<rest>.*)",
    )
)

_DRAW_PATTERN: Final[re.Pattern[str]] = re.compile(r"\b(?:draw|sketch)(?: me)?\b\s*(?P<rest>.*)", re.IGNORECASE)

#: A message that *is* the request, with no verb: "a pic with ...", "another
#: photo of ...", "a porno pic". Anchored at the start and required to be
#: followed by a preposition (or end the message), so "a picture is worth a
#: thousand words" is not an image request. Singular "the" is deliberately not
#: an opener: "the picture of the day was nice" is a statement.
_NOUN_LED_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^\W*(?:(?:now|and|then|also|ok|okay|please)\s+)*(?:an?|another|one|some|more)\s+(?:[\w'-]+\s+){{0,3}}?{_IMAGE_NOUN}\b"
    r"(?=\s+(?:of|with|where|in|on|at|showing|that|like|for|when|while)\b|\s*[.!?]*\s*$)",
    re.IGNORECASE,
)

#: Filler dropped from the descriptors between verb and noun ("a", "me", ...).
_FILLER_WORDS: Final[frozenset[str]] = frozenset({"a", "an", "the", "some", "me", "my", "your", "one", "of"})

#: A short message asking for the same kind of image again. Must match the
#: whole message, so "another one" repeats but "another reason to love you" does not.
_FOLLOWUP_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:(?:send|show|give|make|generate|draw|create)(?:\s+me)?\s+)?"
    r"(?:another(?:\s+(?:one|image|picture|photo|pic))?|one more|more|again|a\s+new\s+one|a\s+different\s+one|next(?:\s+one)?)"
    r"(?:\s+(?:please|pls))?\s*[.!?]*\s*$",
    re.IGNORECASE,
)

#: A change to the picture just made (S8.2, found live: "make it porno" went to the chat model). Short on purpose, and
#: only consulted right after an image, so "make it quick" in ordinary talk is never a picture.
_EDIT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|now|and|but|please|pls|can you|could you)[,\s]+)*"
    r"(?P<change>"
    r"make (?:it|her|him|this|that|them|you|yourself|me) .+"
    r"|(?:same(?: one)?|again|this time|next one),?\s+(?:but\s+|with\s+|without\s+|in\s+|wearing\s+|as\s+)?.+"
    r"|another(?: one)?,?\s+(?:but|with|without|in|wearing|as)\s+.+"
    r"|(?:with|without|wearing|in) .+"
    r"|(?:more|less|even more) .+"
    r"|(?:take|took|strip) (?:it|them|that|those|her \w+|your \w+|everything)\s*(?:off|away)?.*"
    r"|(?:remove|lose|drop|change|swap) (?:the|her|your|his|it|that) .+"
    r"|turn (?:it|her|this|that) into .+"
    r")\s*$",
    re.IGNORECASE,
)
_EDIT_MAX_WORDS: Final[int] = 14


def _descriptors(mid: str) -> str:
    """Return the meaningful words between a trigger verb and the image noun."""
    return " ".join(word for word in mid.split() if word.lower() not in _FILLER_WORDS)


def detect_image_prompt(text: str) -> str | None:
    """Detect image-generation intent in a chat message and extract its prompt.

    The prompt keeps the descriptors the user put *before* the noun: for
    "show me a nude picture of a woman in a garden" it is "nude a woman in a
    garden", not just "a woman in a garden". Dropping them would send the image
    model a prompt that no longer says what was asked for.

    Args:
        text: The chat message to inspect.

    Returns:
        The extracted image prompt if `text` matches a trigger phrase (the
        descriptors plus the text after the trigger, or the full message if
        nothing usable is left), or `None` if no image intent is detected.
    """
    full = text.strip()

    draw = _DRAW_PATTERN.search(text)
    if draw is not None:
        return draw.group("rest").strip(" .!?") or full

    for pattern in _VERB_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        rest = match.group("rest").strip(" .!?")
        if not rest:
            return full
        return " ".join(part for part in (_descriptors(match.group("mid")), rest) if part)

    if _NOUN_LED_PATTERN.search(text) is not None:
        return full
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


def _edit_of(text: str) -> str | None:
    """The change a short follow-up asks for ("make it porno" -> "make it porno"), or `None`."""
    if len(text.split()) > _EDIT_MAX_WORDS:
        return None
    match = _EDIT_PATTERN.match(text)
    return match.group("change").strip(" .!?") if match else None


def detect_image_followup(messages: list[ChatMessage]) -> ImageFollowup | None:
    """Resolve a follow-up to the picture just made: a repeat ("another one") or a change ("make it sexier").

    Only fires when the turn before the latest message was an image, so "more"
    in ordinary conversation is left alone. A change is added to the earlier request, and chains ("make it red",
    then "now without the hat") build on each other.

    Args:
        messages: The full conversation, oldest first, ending with the newest user message.

    Returns:
        The request to make, or `None` if the latest message is not a follow-up to an image turn.
    """
    if len(messages) < 3:
        return None
    request, image_turn, latest = messages[-3], messages[-2], messages[-1]
    if (
        latest.role != ChatRole.USER
        or image_turn.role != ChatRole.ASSISTANT
        or image_turn.content.strip() != IMAGE_PLACEHOLDER
        or request.role != ChatRole.USER
    ):
        return None
    repeat = _FOLLOWUP_PATTERN.match(latest.content) is not None
    change = None if repeat else _edit_of(latest.content)
    if not repeat and change is None:
        return None
    # The earlier request may itself have been a follow-up: resolve it the same way, so its text (and everything the
    # guard must see) carries forward.
    earlier = detect_image_followup(messages[:-2])
    if earlier is not None:
        prompt, guard = earlier.prompt, earlier.guard_text
    else:
        prompt, guard = detect_image_prompt(request.content) or request.content.strip(), request.content
    if change:
        prompt = f"{prompt}, {change}"
    return ImageFollowup(prompt=prompt, guard_text=f"{guard}\n{latest.content}")
