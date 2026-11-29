"""`DbCrisisEventLog` must never break the response (S3.2.2)."""

import logging
from contextlib import asynccontextmanager

import pytest

from src.models.crisis_event import CrisisEvent
from src.services.safety.crisis import CrisisLevel, assess_text
from src.services.safety.crisis_log import DbCrisisEventLog, event_for, reply_event
from src.models.request_context import RequestContext


class Unit:
    def __init__(self, fail_times: int, written: list) -> None:
        self.fail_times, self.written, self.attempts = fail_times, written, 0
        self.events = self

    async def add(self, event: CrisisEvent) -> None:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise ConnectionError("db down")
        self.written.append(event)

    async def commit(self) -> None: ...


def make_log(fail_times: int):  # noqa: ANN202
    written: list = []
    state = {"calls": 0}

    @asynccontextmanager
    async def scope():  # noqa: ANN202
        state["calls"] += 1
        unit = Unit(0 if state["calls"] > fail_times else 1, written)
        yield unit

    return DbCrisisEventLog(scope), written, state


async def test_a_healthy_database_gets_exactly_one_row() -> None:
    log, written, state = make_log(fail_times=0)

    await log.record(reply_event(RequestContext()))

    assert len(written) == 1 and state["calls"] == 1


async def test_one_transient_failure_is_retried_and_still_one_row() -> None:
    log, written, state = make_log(fail_times=1)

    await log.record(reply_event(RequestContext()))

    assert len(written) == 1 and state["calls"] == 2


async def test_a_persistent_failure_never_raises_and_is_logged_loudly(caplog: pytest.LogCaptureFixture) -> None:
    log, written, state = make_log(fail_times=99)

    with caplog.at_level(logging.ERROR):
        await log.record(reply_event(RequestContext()))

    assert written == [] and state["calls"] == 2, "tried twice, then gave up quietly"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2 and all("NOT recorded" in r.getMessage() for r in errors)
    assert all("ConnectionError" in r.getMessage() for r in errors), "the type, never the message"


def test_event_for_carries_level_category_and_rule_ids_only() -> None:
    assessment = assess_text("I'm going to end my life tonight")

    event = event_for(assessment, RequestContext())

    assert (event.source, event.level, event.category) == ("user_message", "imminent", "suicide")
    assert event.signals == assessment.signals and assessment.level is CrisisLevel.IMMINENT
    assert set(event.model_dump()) == {"context", "source", "level", "category", "signals"}
