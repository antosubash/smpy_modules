"""Smoke tests verifying the demo host mounts ``simple_module_webhooks`` cleanly."""

from __future__ import annotations

import pytest
from fastapi.routing import iter_route_contexts
from simple_module_hosting import Settings, create_app


@pytest.fixture(scope="module")
def app():
    return create_app(Settings())


def test_webhooks_registered(app):
    assert "Webhooks" in {m.meta.name for m in app.state.sm.modules}


def test_webhooks_routes_mounted(app):
    api_paths = set(app.openapi()["paths"])
    assert "/api/webhooks/endpoints" in api_paths
    assert "/api/webhooks/deliveries" in api_paths
    assert "/api/webhooks/events" in api_paths
    paths = {r.path for r in iter_route_contexts(app.routes) if r.path}
    assert "/admin/webhooks/" in paths
