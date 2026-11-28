"""Fire-and-forget background tasks that cannot take the process down."""

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)

#: Strong references. The event loop keeps only weak ones, so an unreferenced
#: task can be garbage-collected mid-run and silently never finish.
_running: set["asyncio.Task[Any]"] = set()


def spawn_background(coro: Coroutine[Any, Any, Any], *, name: str) -> "asyncio.Task[Any]":
    """Run a coroutine detached from the caller.

    An exception is logged by type only and never propagated: this is the one
    deliberate catch-all boundary, for work whose failure must not affect the
    request that started it. Messages are not logged because they can contain
    user content.

    Args:
        coro: The work to run.
        name: Label for logs and debugging.

    Returns:
        The task, mainly so tests can await it.
    """
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _running.add(task)

    def _done(finished: "asyncio.Task[Any]") -> None:
        _running.discard(finished)
        if finished.cancelled():
            return
        exc = finished.exception()
        if exc is not None:
            logger.warning("background task %s failed: %s", name, type(exc).__name__)

    task.add_done_callback(_done)
    return task


async def wait_for_background() -> None:
    """Wait for every task started with `spawn_background` to finish.

    For tests and orderly shutdown; request handling never calls this.
    """
    while _running:
        await asyncio.gather(*list(_running), return_exceptions=True)
