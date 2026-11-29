"""Recording crisis interventions (S3.2.2)."""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from src.models.crisis_event import CrisisEvent
from src.models.request_context import RequestContext
from src.repositories.crisis_event_repository import CrisisEventUnitOfWork
from src.services.safety.crisis import CrisisAssessment

logger = logging.getLogger(__name__)


class CrisisEventLog(Protocol):
    """Where interventions are recorded."""

    async def record(self, event: CrisisEvent) -> None:
        """Record one intervention. Must never raise: the user's resources come first."""
        ...


def event_for(assessment: CrisisAssessment, context: RequestContext) -> CrisisEvent:
    """Build the record for a flagged user message (levels and rule ids only; no text)."""
    return CrisisEvent(
        context=context,
        source="user_message",
        level=assessment.level.name.lower(),  # type: ignore[arg-type]
        category=assessment.category,
        signals=assessment.signals,
    )


def reply_event(context: RequestContext) -> CrisisEvent:
    """Build the record for a model reply that was cut off by the output scan."""
    return CrisisEvent(context=context, source="model_reply")


class DbCrisisEventLog:
    """Writes each event to `crisis_events` in its own transaction."""

    def __init__(self, scope: Callable[[], AbstractAsyncContextManager[CrisisEventUnitOfWork]]) -> None:
        """Initialize the log.

        Args:
            scope: Opens an independent unit of work (its own session), like the memory background jobs.
        """
        self._scope = scope

    async def record(self, event: CrisisEvent) -> None:
        """Write the event, retrying once. Any failure is logged (type only) and swallowed.

        A missing row is a compliance gap worth an alert, but never a reason to withhold crisis
        resources from someone who needs them, so this does not raise.
        """
        for attempt in (1, 2):
            try:
                async with self._scope() as unit:
                    await unit.events.add(event)
                    await unit.commit()
                return
            except Exception as exc:  # noqa: BLE001 - recording must never break the response
                logger.error("crisis event NOT recorded (attempt %d): %s", attempt, type(exc).__name__)
