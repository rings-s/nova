"""Stop work nobody is waiting for any more.

Starlette does not cancel a route when its client goes away: the handler runs to
the end and its response is thrown away. For an AI turn that end can be half an
hour off on a CPU model server, and the turn keeps its inference slot until
then (`ai_agents/concurrency.py`, one turn per caller), so a reload or a new
conversation was refused `ai_busy` until the abandoned turn finished.

`unless_disconnected` races the work against the client's `http.disconnect`
and cancels the work, once, when the client wins. Cancelled once and not
repeatedly (as an anyio cancel scope would): the work's `finally` blocks still
await normally, so a session rolls back and a slot is released.

No FastAPI import: it takes a Starlette `Request`, which the route passes in.
"""

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import Any

from starlette.requests import Request

#: Not an HTTP status anyone receives: nginx's "client closed request", logged
#: in the access log in place of a response the client was not there to read.
CLIENT_CLOSED_REQUEST = 499


class ClientDisconnected(Exception):
    """The client left before the work finished; the work was cancelled."""


async def _disconnected(request: Request) -> None:
    # The body was already read for the route's parameters, so the next message
    # the server gives is the disconnect, sent when the client closes.
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def unless_disconnected[T](request: Request, work: Coroutine[Any, Any, T]) -> T:
    """`work`'s result, or `ClientDisconnected` once the client has gone and
    `work` has been cancelled and finished unwinding.

    An error `work` raises is raised unchanged."""
    task = asyncio.ensure_future(work)
    watcher = asyncio.ensure_future(_disconnected(request))
    try:
        await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # Also on our own cancellation (a server shutting down): neither outlives us.
        watcher.cancel()
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    if task.cancelled():
        raise ClientDisconnected
    return task.result()


__all__ = ["CLIENT_CLOSED_REQUEST", "ClientDisconnected", "unless_disconnected"]
