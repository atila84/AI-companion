"""Safety check for every video-generation prompt, whatever backend renders it. The rules are in `media_policy.py`."""

from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.media_policy import check_media_request, is_sexual
from src.services.safety.output_checker import MediaOutputChecker, NoOutputChecker


class VideoContentGuard:
    """Checks video requests before generation, and sexual videos again once they exist."""

    def __init__(self, checker: MediaOutputChecker | None = None) -> None:
        """Initialize the guard.

        Args:
            checker: Looks at finished media. **Defaults to none, which keeps sexual videos refused.**
        """
        self._checker = checker or NoOutputChecker()

    def check_prompt(self, prompt: str, is_uncensored: bool) -> None:
        """Check a request before anything is generated.

        Args:
            prompt: The user's raw message, not the extracted prompt: extraction can drop descriptor words.
            is_uncensored: Whether this request resolved to the 18+ tier.

        Raises:
            SafetyInterventionError: The request is not allowed.
        """
        check_media_request(prompt, is_uncensored=is_uncensored, output_checked=self._checker.available, noun="video")

    async def check_output(self, prompt: str, media_url: str) -> None:
        """Check the finished video of a sexual request before it is shown or stored.

        Args:
            prompt: The request that produced it.
            media_url: The video's URL or data URI.

        Raises:
            SafetyInterventionError: The checker did not positively allow it.
        """
        if is_sexual(prompt) and not await self._checker.allows(media_url):
            raise SafetyInterventionError("The generated video didn't pass a safety check, so it isn't shown.")
