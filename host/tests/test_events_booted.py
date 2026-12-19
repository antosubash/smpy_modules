"""The public surface in the real host: ``main:app`` booted against a migrated database."""

from __future__ import annotations

import pytest
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient
from simple_module_hosting.pipeline.public_access import is_public

CSP_ON_200 = True
CSP_ON_304 = False
"""Measured on the real host (framework 0.0.44): its CSP layer adds the nonce policy to a 200 and
leaves a 304 without one, which is what a conditional response needs (a browser merges a 304's
headers into its cached copy, whose scripts carry the nonce of the policy it was served with;
news #322). Events sets no CSP header itself. If either value flips, the framework changed."""


@pytest.mark.asyncio(loop_scope="session")
async def test_public_routes_wired_by_startup(readonly_booted_host, monkeypatch):
    """``on_startup`` mounts the public routers, exempts them from auth for ``GET`` and
    ``HEAD`` only, adds the rate limits, and returns pagebuilder's 404."""
    app = readonly_booted_host

    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", setup_done)
    paths = {c.path for c in iter_route_contexts(app.routes)}
    rules = app.state.rate_limit_rules
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as http:
        page = await http.get("/events/no-such-event")
        feed = await http.get("/events/calendar.ics")
        missing = await http.get("/events/no-such-event.ics")
        write = await http.post("/events/no-such-event")
        blocks = await http.get("/api/events/public/calendars")
        blocks_post = await http.post("/api/events/public/calendars")
        admin = await http.get("/api/events/calendars")

    assert {
        "/events/",
        "/events/{slug}",
        "/events/c/{calendar}",
        "/events/calendar.ics",
        "/events/sitemap.xml",
        "/events/api/occurrences",
    } <= paths
    assert is_public(app, "GET", "/events/x") is True
    assert is_public(app, "POST", "/events/x") is False
    assert getattr(rules.match("GET", "/events/calendar.ics"), "rate", None) == "60/minute"
    assert getattr(rules.match("GET", "/events/api/occurrences"), "rate", None) == "120/minute"
    assert page.status_code == 404, page.text[:300]
    assert page.headers["cache-control"] == "no-store"
    assert "PageBuilder/PublicNotFound" in page.text
    assert feed.status_code == 200
    assert feed.headers["content-type"] == "text/calendar; charset=utf-8"
    assert feed.content.startswith(b"BEGIN:VCALENDAR\r\n")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Not found", "code": "not_found"}
    assert write.status_code not in (200, 404)
    assert blocks.status_code == 200, blocks.text[:300]
    assert blocks.json()["calendars"] == []
    assert blocks_post.status_code in (401, 403, 405)
    assert admin.status_code in (401, 403)


@pytest.mark.asyncio(loop_scope="session")
async def test_not_modified_carries_what_we_pin(readonly_booted_host, monkeypatch):
    """Pin cache headers and CSP presence on 200 vs 304 from public event feeds."""
    app = readonly_booted_host

    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", setup_done)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as http:
        first = await http.get("/events/calendar.ics")
        second = await http.get(
            "/events/calendar.ics", headers={"If-None-Match": first.headers["etag"]}
        )
        sitemap = await http.get("/events/sitemap.xml")
        sitemap_304 = await http.get(
            "/events/sitemap.xml", headers={"If-None-Match": sitemap.headers["etag"]}
        )

    for ok, not_modified in ((first, second), (sitemap, sitemap_304)):
        assert ok.status_code == 200 and not_modified.status_code == 304
        assert not_modified.content == b""
        for name in ("etag", "cache-control", "vary"):
            assert not_modified.headers[name] == ok.headers[name], name
        assert ("content-security-policy" in not_modified.headers) == CSP_ON_304
        assert ("content-security-policy" in ok.headers) == CSP_ON_200


@pytest.mark.asyncio(loop_scope="session")
async def test_generated_urls_ignore_a_spoofed_host(readonly_booted_host, monkeypatch):
    """With ``public_base_url`` set, no generated URL carries a client-supplied host."""
    from sm_events.core import host_settings

    app = readonly_booted_host

    async def setup_done(_app) -> bool:
        return True

    monkeypatch.setattr(app.state.sm.setup_registry, "is_setup_complete", setup_done)
    spoof = {"X-Forwarded-Host": "evil.test", "X-Forwarded-Proto": "http"}
    paths = ("/events/", "/events/calendar.ics", "/events/sitemap.xml")
    configured: dict[str, object] = {}
    guessed: dict[str, object] = {}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as http:
        live = host_settings.host_settings(app)
        for slot, base in ((configured, "https://events.example.org"), (guessed, "")):
            monkeypatch.setattr(live, "public_base_url", base, raising=False)
            for path in paths:
                slot[path] = await http.get(path, headers={"Host": "evil.test"} | spoof)

    for path, got in configured.items():
        assert got.status_code == 200, path
        assert "evil.test" not in got.text, path
        if path == "/events/":
            assert "https://events.example.org/events/" in got.text, path

    for path, got in guessed.items():
        assert got.status_code == 200, path
        if path == "/events/":
            assert "http://evil.test/events/" in got.text, path
        assert "host" in got.headers.get("vary", "").lower(), path
