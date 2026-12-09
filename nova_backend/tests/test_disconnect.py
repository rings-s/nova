"""`core/disconnect.py`: work is cancelled when its client goes away. No DB."""

import asyncio

import pytest
from starlette.requests import Request

from app.core.disconnect import ClientDisconnected, unless_disconnected
from app.modules.ai_agents.concurrency import InferenceGate
from app.modules.ai_agents.exceptions import AiBusyError


def _request(gone: asyncio.Event) -> Request:
    """A request whose body was read, and whose client leaves when `gone` is set."""

    async def receive() -> dict:
        await gone.wait()
        return {"type": "http.disconnect"}

    return Request({"type": "http", "method": "POST", "headers": []}, receive)


async def test_returns_the_result_while_the_client_waits():
    async def work() -> str:
        return "reply"

    assert await unless_disconnected(_request(asyncio.Event()), work()) == "reply"


async def test_raises_the_works_own_error_unchanged():
    async def work() -> None:
        raise AiBusyError("busy")

    with pytest.raises(AiBusyError):
        await unless_disconnected(_request(asyncio.Event()), work())


async def test_cancels_the_work_once_the_client_leaves_and_lets_it_unwind():
    gone = asyncio.Event()
    unwound = asyncio.Event()

    async def work() -> None:
        try:
            gone.set()
            await asyncio.sleep(3600)
        finally:
            # Cancelled once, not repeatedly: cleanup that awaits still runs.
            await asyncio.sleep(0)
            unwound.set()

    with pytest.raises(ClientDisconnected):
        await unless_disconnected(_request(gone), work())
    assert unwound.is_set()


async def test_an_abandoned_turn_frees_the_callers_slot():
    """The bug: a reload left the old turn running, and the next message was
    refused `ai_busy` ("already have a message being answered") until it ended."""
    gate = InferenceGate(max_concurrent=1, queue_wait_seconds=0.1)
    gone = asyncio.Event()

    async def long_turn() -> None:
        async with gate.slot("staff-1"):
            gone.set()
            await asyncio.sleep(3600)

    with pytest.raises(ClientDisconnected):
        await unless_disconnected(_request(gone), long_turn())

    async with gate.slot("staff-1"):
        pass  # neither "already answering" nor "busy"
