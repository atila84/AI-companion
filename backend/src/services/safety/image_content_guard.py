"""Safety check for every image-generation prompt, whatever backend renders it. The rules are in `media_policy.py`."""

from src.services.safety.exceptions import SafetyInterventionError
from src.services.safety.media_policy import check_media_request, is_sexual
from src.services.safety.output_checker import MediaOutputChecker, NoOutputChecker


class ImageContentGuard:
    """Checks image requests before generation, and sexual images again once they exist."""

    def __init__(self, checker: MediaOutputChecker | None = None) -> None:
        """Initialize the guard.

        Args:
            checker: Looks at finished media. **Defaults to none, which keeps sexual images refused.**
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
        check_media_request(prompt, is_uncensored=is_uncensored, output_checked=self._checker.available, noun="image")

    def check_backend(self, prompt: str, external: bool) -> None:
        """Refuse to send a sexual request to someone else's server: it is checked and kept on this machine only.

        Raises:
            SafetyInterventionError: The request is sexual and the backend is external.
        """
        if external and is_sexual(prompt):
            raise SafetyInterventionError("Explicit pictures are only made by the local image generator. Pick it under Model.")

    async def check_output(self, prompt: str, media_url: str) -> None:
        """Check the finished image of a sexual request before it is shown or stored.

        Args:
            prompt: The request that produced it.
            media_url: The image's URL or data URI.

        Raises:
            SafetyInterventionError: The checker did not positively allow it.
        """
        if is_sexual(prompt) and not await self._checker.allows(media_url):
            raise SafetyInterventionError("The generated image didn't pass a safety check, so it isn't shown.")
