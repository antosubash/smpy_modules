from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from simple_module_core.web.health import HealthRegistry, HealthStatus
from sm_realtime import module as realtime_module
from sm_realtime.hub import redis_transport
from sm_realtime.module import RealtimeModule
from tests.support.fake_redis import FakeBroker


async def test_redis_health_check_uses_current_transport_after_restart(monkeypatch):
    broker = FakeBroker()
    monkeypatch.setattr(redis_transport, "_redis_client", broker.client)
    monkeypatch.setattr(realtime_module, "web_channel", AsyncMock(return_value="sm.realtime.test"))
    app = FastAPI()
    health = HealthRegistry()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(redis_url="redis://fake"), health_registry=health
    )
    module = RealtimeModule()

    for _ in range(2):
        await module.on_startup(app)
        try:
            (check,) = health.all_checks
            assert (await check.check()).status == HealthStatus.HEALTHY
        finally:
            await module.on_shutdown(app)


async def test_redis_health_check_without_running_transport_is_healthy():
    from sm_realtime.hub.redis_transport import redis_health_check

    result = await redis_health_check(lambda: None).check()
    assert result.status == HealthStatus.HEALTHY
