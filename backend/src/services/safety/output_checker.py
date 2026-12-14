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



class UncheckedLocalImages:
    """**Development only** (S8.2): lets explicit images through without looking at them.

    No local checker can judge apparent age well enough (measured 2026-12-14, `product/tasks.md` S8.2), and the owner
    chose to have explicit pictures in development before one exists. Everything else still applies: verified adults
    on the 18+ tier only, youth-coded and non-consent requests refused, an adult-over-25 prompt and a youth negative
    prompt on every picture, and a local backend only: anything that is not a `data:` URI (an outside service's URL) is
    refused. `Settings` refuses `ALLOW_UNCHECKED_EXPLICIT_IMAGES` in production.
    """

    available = True

    async def allows(self, media_url: str) -> bool:
        """Allow only images made on this machine."""
        return media_url.startswith("data:image/")
