import asyncio

import pytest
from sm_realtime.web.endpoints import views


async def _one_event():
    yield "event: hello\ndata: {}\n\n"
    await asyncio.Event().wait()


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("stalled_message", ["http.response.start", "http.response.body"])
async def test_stalled_client_is_closed_and_slot_released(
    monkeypatch, spec_version, stalled_message
):
    monkeypatch.setattr(views, "SEND_TIMEOUT_SECONDS", 0.01)
    released = asyncio.Event()
    response = views._StreamResponse(_one_event(), released.set)
    stalled = asyncio.Event()

    async def send(message):
        if message["type"] == stalled_message:
            await stalled.wait()  # the client never drains its socket

    async def receive():
        await asyncio.Event().wait()

    scope = {"type": "http", "asgi": {"spec_version": spec_version}}
    await asyncio.wait_for(response(scope, receive, send), timeout=5)
    assert released.is_set()
