from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sm_realtime.contracts import ChannelSpec, register_channel
from sm_realtime.core.settings import get_app_services
from sm_realtime.module import RealtimeModule


@pytest.mark.parametrize("enabled", [True, False])
async def test_consumer_channel_can_register_again_after_restart(enabled):
    app = FastAPI()
    app.state.sm = SimpleNamespace(settings=SimpleNamespace(redis_url=None))
    get_app_services(app).settings.enabled = enabled
    module = RealtimeModule()

    for _ in range(2):
        await module.on_startup(app)
        try:
            # A consumer module registers its channel on every startup, as documented.
            register_channel(app, ChannelSpec("notes.note", "notes.view"))
            assert "notes.note" in get_app_services(app).channels
        finally:
            await module.on_shutdown(app)

    assert get_app_services(app).channels == {}
