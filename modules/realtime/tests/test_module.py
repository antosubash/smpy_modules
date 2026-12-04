"""Tests for the realtime module's host registration."""

from types import SimpleNamespace
from unittest.mock import Mock

from sm_realtime.core.settings import RealtimeSettings
from sm_realtime.module import RealtimeModule


def test_meta_and_settings_defaults() -> None:
    meta = RealtimeModule.meta
    assert meta.name == "realtime"
    assert meta.route_prefix == "/api/realtime"
    assert meta.view_prefix == "/realtime"
    assert meta.i18n_audience == "admin"
    assert RealtimeSettings().model_dump() == {
        "enabled": True,
        "heartbeat_seconds": 15,
        "max_stream_seconds": 900,
        "max_streams_per_user": 5,
        "max_streams_per_tenant": 500,
        "max_streams_per_ip": 20,
        "client_throttle_ms": 1000,
    }


def test_permissions_registered() -> None:
    registry = SimpleNamespace(add_group=Mock(), map_role=Mock())
    RealtimeModule().register_permissions(registry)

    registry.add_group.assert_called_once_with(
        "realtime", ["realtime.view_diagnostics"], label_key="realtime.permission_group"
    )
    registry.map_role.assert_called_once_with("admin", ["realtime.view_diagnostics"])
