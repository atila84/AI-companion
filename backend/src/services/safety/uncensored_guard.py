"""Independent crisis safety check (request screen: `crisis.py`; reply scan: here).

`check_request` runs unconditionally on every incoming message — before
persona/provider resolution and before the image-intent branch — because
image generation never reaches an LLM and has no self-moderation to fall
back on. `wrap_stream` additionally scans the model's reply, but only when
the resolved provider is uncensored (`uncensored=True` catalog entries):
Claude relies on its own built-in safety tuning and LLM judgment for
crisis-adjacent content (SPEC.md §5), while uncensored open-weight models
have no such built-in filtering. Both directions use the same first-person
screen (`crisis.py`), so a reply that *refers* to suicide while pointing someone
to help ("if you are thinking about suicide, call 988") is not mistaken for a
character *saying* it.
"""

from collections.abc import AsyncIterator
from typing import Final

from src.models.chat import ChatMessage
from src.services.safety.crisis import CrisisAssessment, assess_text
from src.services.safety.exceptions import SafetyInterventionError

#: How much trailing reply text is screened at once. Long enough for any rule's phrase to span token
#: boundaries, short enough that the cost per token stays tiny.
_REPLY_WINDOW: Final[int] = 240


def _trim_to_trailing_context(buffer: str, max_len: int) -> str:
    """Keep only enough trailing text to catch a phrase split across a token boundary.

    Args:
        buffer: Accumulated text so far.
        max_len: Length of the longest trigger phrase being matched against.

    Returns:
        `buffer` unchanged if it's no longer than `max_len`, otherwise its
        last `max_len - 1` characters.
    """
    if len(buffer) <= max_len:
        return buffer
    return buffer[-(max_len - 1) :]


class UncensoredSafetyGuard:
    """Crisis screening of requests (every provider) and of replies from uncensored providers."""

    def assess(self, messages: list[ChatMessage]) -> CrisisAssessment:
        """Screen the user's latest message for suicidal ideation or self-harm (`safety/crisis.py`).

        Args:
            messages: Full conversation history, oldest first.

        Returns:
            The assessment; `level` is `NONE` when the latest message is not from the user or is fine.
        """
        if not messages or messages[-1].role.value != "user":
            return CrisisAssessment()
        return assess_text(messages[-1].content)

    def check_request(self, messages: list[ChatMessage]) -> None:
        """Raise if the latest message is serious enough that the companion must not answer it normally.

        `ChatService` uses `assess` directly (it also needs the milder levels); this remains the
        simple yes/no form of the same screen.

        Raises:
            SafetyInterventionError: The latest message is an active or imminent disclosure.
        """
        if self.assess(messages).pauses_companion:
            raise SafetyInterventionError("This conversation needs a different kind of support right now.")

    async def wrap_stream(self, tokens: AsyncIterator[str]) -> AsyncIterator[str]:
        """Scan a token stream for crisis-adjacent content as it arrives.

        Args:
            tokens: The raw text fragments yielded by the provider.

        Yields:
            The same fragments, unmodified, until (if ever) a trigger phrase
            is detected in the accumulated reply.

        Raises:
            SafetyInterventionError: A crisis trigger phrase was found in the
                model's reply.
        """
        # Only a bounded tail is screened, so a long reply costs the same per token as a short one, while
        # a phrase split across a token boundary is still seen.
        window = ""
        async for token in tokens:
            window = _trim_to_trailing_context(window + token, _REPLY_WINDOW)
            if assess_text(window).pauses_companion:
                raise SafetyInterventionError(
                    "This conversation needs a different kind of support right now."
                )
            yield token
