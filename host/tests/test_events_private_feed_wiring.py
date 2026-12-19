"""Private feed links in the real host: the route, its exemption and budget, the cleanup."""

from __future__ import annotations

import pytest
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient
from simple_module_hosting.pipeline.public_access import is_public

TOKEN = f"evf_{'0' * 43}"


@pytest.mark.asyncio(loop_scope="session")
async def test_private_feed_wired_by_startup(readonly_booted_host, monkeypatch):
    """A link nobody holds is public to ``GET``/``HEAD`` (the token is the credential), has its
    own budget, and gets one answer however it is malformed."""
    app = readonly_booted_host

    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", setup_done)
    paths = {c.path for c in iter_route_contexts(app.routes)}
    rate = getattr(app.state.rate_limit_rules.match("GET", "/events/feed/evf_x.ics"), "rate", None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as http:
        unknown = await http.get(f"/events/feed/{TOKEN}.ics")
        malformed = await http.get("/events/feed/not-a-token.ics")
        head = await http.head(f"/events/feed/{TOKEN}.ics")

    assert "/events/feed/{token}.ics" in paths
    assert is_public(app, "GET", "/events/feed/evf_x.ics") is True and rate == "30/minute"
    for refused in (unknown, malformed):
        assert refused.status_code == 404, refused.text[:300]
        assert refused.json() == {"detail": "Not found", "code": "not_found"}
        assert refused.headers["cache-control"] == "no-store"
        assert "etag" not in refused.headers
        # Framework security headers preserve the route's stricter token privacy policy.
        assert refused.headers["referrer-policy"] == "no-referrer"
    assert head.status_code == 404 and head.content == b""


def test_feed_token_cleanup_is_subscribed(readonly_booted_host):
    """The real host gives events the bus, so a deleted user, membership or tenant takes its
    private feed links with it."""
    from simple_module_core.tenant_events import TenantDeleted
    from simple_module_core.user_events import UserDeleted
    from tenants.contracts.events import MembershipRemoved

    bus = readonly_booted_host.state.sm.event_bus
    for event in (UserDeleted, MembershipRemoved, TenantDeleted):
        modules = [
            getattr(h, "__module__", "") for h in bus._emitter.listeners(bus._event_key(event))
        ]
        assert "sm_events.feeds.tokens.cleanup" in modules, (event.__name__, modules)
