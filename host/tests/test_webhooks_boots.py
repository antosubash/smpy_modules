"""Smoke tests verifying the demo host mounts ``simple_module_webhooks`` cleanly."""

from __future__ import annotations

from fastapi.routing import iter_route_contexts


def test_webhooks_registered(host_app):
    assert "Webhooks" in {m.meta.name for m in host_app.state.sm.modules}


def test_webhooks_routes_mounted(host_app):
    api_paths = set(host_app.openapi()["paths"])
    assert "/api/webhooks/endpoints" in api_paths
    assert "/api/webhooks/deliveries" in api_paths
    assert "/api/webhooks/events" in api_paths
    paths = {r.path for r in iter_route_contexts(host_app.routes) if r.path}
    assert "/admin/webhooks/" in paths
