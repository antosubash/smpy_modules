import asyncio
from unittest.mock import AsyncMock

import pytest
from sm_realtime.web.endpoints.views import _StreamResponse


async def _one_event():
    yield "event: hello\ndata: {}\n\n"
    await asyncio.Event().wait()


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("stalled_message", ["http.response.start", "http.response.body"])
async def test_stalled_client_is_closed_and_slot_released(
    monkeypatch, spec_version, stalled_message
):
    loop = asyncio.get_running_loop()
    real_clock = loop.time
    start = real_clock()
    now = start
    resumed_at = None

    def clock():
        return now if resumed_at is None else now + real_clock() - resumed_at

    monkeypatch.setattr(loop, "time", clock)
    release = AsyncMock()
    response = _StreamResponse(_one_event(), release)
    stalled = asyncio.Event()

    async def send(message):
        if message["type"] == stalled_message:
            stalled.set()
            await asyncio.Event().wait()  # the client never drains its socket

    async def receive():
        await asyncio.Event().wait()

    scope = {"type": "http", "asgi": {"spec_version": spec_version}}
    serving = asyncio.create_task(response(scope, receive, send))
    try:
        # Let both ASGI variants enter the send while the clock is frozen.
        for _ in range(10):
            if stalled.is_set():
                break
            await asyncio.sleep(0)
        assert stalled.is_set()

        now = start + 29.9
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        release.assert_not_awaited()

        now = start + 30
        resumed_at = real_clock()
        await asyncio.wait_for(serving, timeout=1)
        release.assert_awaited_once_with()
    finally:
        if not serving.done():
            serving.cancel()
            await asyncio.gather(serving, return_exceptions=True)
