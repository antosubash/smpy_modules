import importlib

import pytest
from sm_realtime.contracts import broadcast
from sm_realtime.contracts.testing import capture_broadcasts

broadcast_module = importlib.import_module("sm_realtime.contracts.broadcast")


@pytest.mark.asyncio
async def test_fake_records_and_restores():
    original = broadcast_module._active_hub
    for _ in range(2):
        with capture_broadcasts() as fake:
            assert fake.messages == []
            await broadcast("test.first", tenant_id="a")
            await broadcast("test.second", tenant_id="a")
            assert fake.for_channel("test.first") == fake.messages[:1]
            assert len(fake.messages) == 2
            fake.clear()
            assert fake.messages == []
        assert broadcast_module._active_hub is original
