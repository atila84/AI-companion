"""Fair-use limits (S4.2.2): keep any one user from becoming a negative-margin user.

`VISION.md` §5: margin inverts at roughly 6x median usage, and the trigger for limits is any user above
3x median. This enforces per-tier ceilings over a rolling window, using the same `usage_events` that cost
reporting reads, so what is limited is what is measured.

Two rules shape it: a limit is checked **before** a generation (a user can overshoot by the one reply in
flight, which is cheaper than estimating cost up front), and **safety outranks limits**: callers never
check a crisis disclosure (`api/routes/chat.py`).
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Final, Literal, Protocol
from uuid import UUID

from src.config import Settings, TierLimits
from src.models.usage import MICROS_PER_USD, Allowance, UsageSnapshot, WindowUsage

Kind = Literal["chat", "image", "video"]

#: A user whose tier is not listed gets the strictest default, never the most generous.
FALLBACK_TIER: Final[str] = "free"


class UsageReader(Protocol):
    """The slice of `UsageRepository` this needs."""

    async def window_usage(self, user_id: UUID, since: datetime) -> WindowUsage:
        """What the user used since `since`."""
        ...


class UsageLimitReached(Exception):
    """Raised when a user has used their tier's allowance for a window."""

    def __init__(self, resource: str, retry_after_seconds: int) -> None:
        """Describe which allowance ran out and when something frees up.

        Args:
            resource: `messages`, `images`, `videos` or `budget`.
            retry_after_seconds: Seconds until the oldest counted usage leaves the window.
        """
        super().__init__(resource)
        self.resource = resource
        self.retry_after_seconds = retry_after_seconds


class FairUseService:
    """Decides whether a user may generate something more, and reports how much they have used."""

    def __init__(self, usage: UsageReader, settings: Settings, now: Callable[[], datetime] | None = None) -> None:
        """Initialize the service.

        Args:
            usage: Reads the window's usage.
            settings: Supplies the tier limits and window.
            now: Injectable clock, for tests.
        """
        self._usage = usage
        self._settings = settings
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _limits(self, tier: str) -> TierLimits:
        limits = self._settings.tier_limits
        return limits.get(tier) or limits.get(FALLBACK_TIER) or TierLimits()

    def memory_window_days(self, tier: str) -> int | None:
        """How many days back this tier's companion remembers (`None` = all of it).

        Like entitlements, only applied when a billing provider is configured: with none, nobody can upgrade, so a
        window would just shorten everyone's memory for a reason they cannot act on.
        """
        if self._settings.billing_provider == "none":
            return None
        return self._limits(tier).memory_window_days

    def _since(self) -> datetime:
        return self._now() - timedelta(hours=self._settings.fair_use_window_hours)

    def _frees_up_in(self, usage: WindowUsage) -> int:
        """Seconds until the oldest counted usage ages out: the earliest moment an allowance can grow back."""
        if usage.oldest_at is None:
            return 1
        window = timedelta(hours=self._settings.fair_use_window_hours)
        return max(1, int((usage.oldest_at + window - self._now()).total_seconds()))

    async def check(self, user_id: UUID, tier: str, kind: Kind) -> None:
        """Raise if the user may not generate one more `kind`. A no-op when fair use is switched off.

        Args:
            user_id: The user.
            tier: Their subscription tier.
            kind: What they are about to generate.

        Raises:
            UsageLimitReached: The budget or the allowance for `kind` is used up.
        """
        if not self._settings.fair_use_enabled:
            return
        limits = self._limits(tier)
        usage = await self._usage.window_usage(user_id, self._since())
        if limits.cost_budget_usd_per_day is not None and usage.cost_micros >= limits.cost_budget_usd_per_day * MICROS_PER_USD:
            raise UsageLimitReached("budget", self._frees_up_in(usage))
        used, cap, name = {
            "chat": (usage.messages, limits.messages_per_day, "messages"),
            "image": (usage.images, limits.images_per_day, "images"),
            "video": (usage.videos, limits.videos_per_day, "videos"),
        }[kind]
        if cap is not None and used >= cap:
            raise UsageLimitReached(name, self._frees_up_in(usage))

    async def snapshot(self, user_id: UUID, tier: str) -> UsageSnapshot:
        """The user's own usage against their limits (S4.2.3). Shows counts and a budget percentage, never dollars."""
        limits = self._limits(tier)
        usage = await self._usage.window_usage(user_id, self._since())
        budget = limits.cost_budget_usd_per_day
        return UsageSnapshot(
            tier=tier,
            window_hours=self._settings.fair_use_window_hours,
            messages=Allowance(used=usage.messages, limit=limits.messages_per_day),
            images=Allowance(used=usage.images, limit=limits.images_per_day),
            videos=Allowance(used=usage.videos, limit=limits.videos_per_day),
            budget_used_percent=None if budget in (None, 0) else round(usage.cost_micros / (budget * MICROS_PER_USD) * 100),  # type: ignore[operator]
            resets_in_seconds=None if usage.oldest_at is None else self._frees_up_in(usage),
        )
