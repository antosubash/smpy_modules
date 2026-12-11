from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from simple_module_core.web.health import HealthRegistry
from sm_realtime import module as realtime_module
from sm_realtime.core.settings import get_app_services
from sm_realtime.module import RealtimeModule


async def test_failed_redis_startup_unwinds_realtime_registration(monkeypatch):
    monkeypatch.setattr(realtime_module, "web_channel", AsyncMock(return_value="sm.realtime.test"))
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(redis_url="invalid://localhost"),
        health_registry=HealthRegistry(),
    )
    module = RealtimeModule()
    services = get_app_services(app)
    try:
        with pytest.raises(ValueError, match="Redis URL"):
            await module.on_startup(app)

        assert services.hub is None
        assert services.transport is None
        assert services.uninstall_exit_hook is None
        assert not services.channels
    finally:
        await module.on_shutdown(app)
