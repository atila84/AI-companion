"""The seam for looking at finished media before anyone sees it (S7.10).

Sexual pictures and clips are refused while `available` is false. A real checker must estimate apparent age as well as
content, and must treat doubt and its own failure as "no". None is integrated yet, deliberately: choosing one is a
safety and legal decision, and a weak one would be worse than none because it would unlock the tier.
"""

from typing import Protocol


class MediaOutputChecker(Protocol):
    """Decides whether finished media may be shown."""

    available: bool

    async def allows(self, media_url: str) -> bool:
        """Whether this URL or data URI may be shown. Doubt is `False`."""
        ...


class NoOutputChecker:
    """The default: nothing looks at the result, so nothing that needs looking at may be generated."""

    available = False

    async def allows(self, media_url: str) -> bool:
        """Refuse: there is nothing here that could judge it."""
        return False
