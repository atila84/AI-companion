"""Recording what each generation costs (S4.2.1)."""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from src.models.request_context import RequestContext
from src.models.usage import UsageEvent, UsageKind
from src.repositories.usage_repository import UsageUnitOfWork
from src.services.usage.pricing import Priced, UsagePricing

logger = logging.getLogger(__name__)


class UsageLog(Protocol):
    """Where usage events are written."""

    async def record(self, event: UsageEvent) -> None:
        """Write one event. Must never raise: metering must not break a reply."""
        ...


class DbUsageLog:
    """Writes each event to `usage_events` in its own transaction."""

    def __init__(self, scope: Callable[[], AbstractAsyncContextManager[UsageUnitOfWork]]) -> None:
        """Initialize the log.

        Args:
            scope: Opens an independent unit of work (its own session).
        """
        self._scope = scope

    async def record(self, event: UsageEvent) -> None:
        """Write the event, retrying once. A failure is logged (type only) and swallowed.

        A missing event under-reports cost, which is worth an alert, but is never a reason to fail the
        reply the user is waiting for.
        """
        for attempt in (1, 2):
            try:
                async with self._scope() as unit:
                    await unit.events.add(event)
                    await unit.commit()
                return
            except Exception as exc:  # noqa: BLE001 - metering must never break the response
                logger.error("usage event NOT recorded (attempt %d): %s", attempt, type(exc).__name__)


class UsageMeter:
    """Prices a generation and records it. The one object the rest of the code talks to."""

    def __init__(self, pricing: UsagePricing, log: UsageLog) -> None:
        """Initialize the meter.

        Args:
            pricing: Turns tokens and units into a cost.
            log: Where events go.
        """
        self._pricing = pricing
        self._log = log

    async def record(
        self,
        kind: UsageKind,
        context: RequestContext,
        catalog_id: str | None,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        units: int = 0,
    ) -> None:
        """Price and record one generation. Never raises.

        Args:
            kind: What was generated.
            context: Who and where.
            catalog_id: Catalog id of the model, if the resolver reported one.
            input_tokens: Estimated tokens sent (text kinds).
            output_tokens: Estimated tokens produced (text kinds).
            units: Images or videos generated (media kinds).
        """
        try:
            priced = self._price(kind, catalog_id, input_tokens, output_tokens, units)
            await self._log.record(
                UsageEvent(
                    user_id=context.user_id,
                    session_id=context.session_id,
                    kind=kind,
                    model_id=catalog_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    units=units,
                    cost_micros=priced.cost_micros,
                    priced=priced.priced,
                )
            )
        except Exception as exc:  # noqa: BLE001 - metering must never break the response
            logger.error("usage event NOT recorded: %s", type(exc).__name__)

    def _price(self, kind: UsageKind, catalog_id: str | None, tin: int, tout: int, units: int) -> Priced:
        if kind in ("image", "image_retry"):  # a retry (S8.11) costs a whole picture
            return self._pricing.image(catalog_id, units)
        if kind == "video":
            return self._pricing.video(catalog_id, units)
        return self._pricing.text(catalog_id, tin, tout)
