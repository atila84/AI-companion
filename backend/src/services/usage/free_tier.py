"""What free chat may cost (S7.9): which model it runs on, and a daily ceiling for everyone together.

Per-user limits do not bound the total: anyone can open another account. This does.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Final, Protocol

from src.config import Settings
from src.models.usage import MICROS_PER_USD

#: How long to suggest waiting. The window rolls, so capacity returns gradually rather than at a fixed time.
RETRY_AFTER_SECONDS: Final[int] = 1800
WINDOW: Final[timedelta] = timedelta(hours=24)


class FreeCostReader(Protocol):
    """The slice of `UsageRepository` this needs."""

    async def free_cost_micros(self, since: datetime, paid_tiers: list[str]) -> int:
        """What guests and unpaid users cost together since `since`."""
        ...


class FreeCapacityReached(Exception):
    """Raised when guests and free users together have used the day's budget."""

    retry_after_seconds = RETRY_AFTER_SECONDS


class FreeTierPolicy:
    """Keeps free use generous for a person and bounded in total."""

    def __init__(self, usage: FreeCostReader, settings: Settings, now: Callable[[], datetime] | None = None) -> None:
        """Initialize the policy.

        Args:
            usage: Reads what free use has cost.
            settings: Supplies the model, the budget and which tiers are paid.
            now: Injectable clock, for tests.
        """
        self._usage = usage
        self._settings = settings
        self._now = now or (lambda: datetime.now(timezone.utc))

    def _is_free(self, tier: str | None) -> bool:
        """Anyone not on a known paid tier is free, so an unrecognised tier is never the generous case."""
        return tier not in self._settings.plans

    def model_for(self, tier: str | None, requested: str | None) -> str | None:
        """Return the text model to use, whatever the client asked for.

        Guests always run on the free model. Signed-in free users do once a billing provider is configured: before
        that nobody can upgrade, and the only users are the people building this.

        Args:
            tier: The user's tier; `None` for a guest.
            requested: The client's choice.
        """
        free_model = self._settings.free_model_id
        if free_model is None or not self._is_free(tier):
            return requested
        if tier is not None and self._settings.billing_provider == "none":
            return requested
        return free_model

    async def check_capacity(self, tier: str | None) -> None:
        """Raise if this is free use and the shared daily budget is spent. Never call it for a crisis disclosure.

        Args:
            tier: The user's tier; `None` for a guest.

        Raises:
            FreeCapacityReached: The budget is spent.
        """
        budget = self._settings.free_daily_budget_usd
        if budget is None or not self._settings.fair_use_enabled or not self._is_free(tier):
            return
        spent = await self._usage.free_cost_micros(self._now() - WINDOW, list(self._settings.plans))
        if spent >= budget * MICROS_PER_USD:
            raise FreeCapacityReached()
