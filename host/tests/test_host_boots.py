"""Smoke tests: the demo host boots and mounts its modules.

These catch wiring breaks (missing dependency, entry point typo, route
prefix collision) that module-level tests can't see because they build a
minimal app instead of the real host.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.routing import iter_route_contexts
from simple_module_core.modules.app_state import get_body_limits
from starlette.routing import compile_path

REPO = Path(__file__).resolve().parents[2]


def _module_names(app) -> set[str]:
    return {m.meta.name for m in app.state.sm.modules}


def _route_paths(app) -> set[str]:
    """Every path the app serves, view routes included (FastAPI 0.141+ wraps sub-routers)."""
    return {r.path for r in iter_route_contexts(app.routes) if r.path}


def _repo_module_names() -> set[str]:
    """Every repo module's ``ModuleMeta.name``, discovered from ``modules/*/pyproject.toml``."""
    names: set[str] = set()
    for path in sorted((REPO / "modules").glob("*/pyproject.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        entries = data.get("project", {}).get("entry-points", {}).get("simple_module", {})
        for spec in entries.values():
            mod_path, cls_name = spec.split(":", 1)
            cls = getattr(importlib.import_module(mod_path), cls_name)
            names.add(cls.meta.name)
    assert names
    return names


REPO_MODULES = _repo_module_names()


def test_core_and_optional_modules_registered(host_app):
    from site_lock.core.settings import SiteLockSettings

    names = _module_names(host_app)
    assert {"Auth", "Users", "Dashboard", "Permissions"} <= names
    assert {"ApiTokens", "AuditLog", "Mail", "FeatureFlags", "SiteLock"} <= names
    assert SiteLockSettings().enabled is False
    assert {
        "PageBuilder",
        "Ai",
        "Chat",
        "Search",
        "Workflows",
        "Notifications",
        "Events",
        "Newsletter",
    } <= names
    assert names >= REPO_MODULES


def test_openapi_schema_generates(host_app):
    assert host_app.openapi()["openapi"].startswith("3.")


def test_module_routes_mounted(host_app):
    api_paths = set(host_app.openapi()["paths"])
    paths = _route_paths(host_app)
    assert {"/api/pagebuilder/pages", "/pagebuilder/media"} <= paths
    assert {"/api/ai/settings", "/api/ai/test"} <= api_paths
    assert {"/admin/ai/", "/ai", "/ai/{path:path}"} <= paths
    assert "/api/chat/context" in api_paths
    assert "/chat/" in paths
    assert {"/realtime/stream", "/api/realtime/test"} <= paths
    assert {
        "/api/search/admin",
        "/api/search/public",
        "/api/search/public/suggest",
        "/api/search/status",
    } <= api_paths
    assert "/admin/search/" in paths


def test_realtime_origin_middleware_wraps_auth(host_app):
    # The handshake revocation check snapshots hub generation before auth resolves principal.
    names = [m.cls.__name__ for m in host_app.user_middleware]  # outermost first
    assert names.index("OriginStreamMiddleware") < names.index("AuthMiddleware")


def test_events_wiring(host_app):
    from sm_events.core.tenancy.request_context import RequestContextMiddleware

    paths = _route_paths(host_app)
    assert {
        "/admin/events/",
        "/admin/events/calendars",
        "/admin/events/categories",
        "/admin/events/import",
        "/admin/events/list",
        "/admin/events/reminders",
        "/admin/events/edit/new",
        "/admin/events/edit/{event_id}",
    } <= paths
    items = [i for i in host_app.state.sm.menu_registry.all_items if i.key.startswith("events.")]
    assert next(i for i in items if not i.parent).url == "/admin/events/"
    assert {i.url: i.permissions for i in items} == {
        "/admin/events/": ["events.view"],
        "/admin/events/list": ["events.view"],
        "/admin/events/calendars": ["events.view"],
        "/admin/events/categories": ["events.view", "events.manage"],
        "/admin/events/import": ["events.view", "events.manage"],
        "/admin/events/reminders": ["events.view"],
    }
    assert host_app.state.sm.resource_types.get("events.calendar") is not None
    assert RequestContextMiddleware in {m.cls for m in host_app.user_middleware}


def test_newsletter_wiring(host_app):
    routes = {
        (ctx.path, m) for ctx in iter_route_contexts(host_app.routes) for m in ctx.methods or ()
    }
    assert {
        ("/admin/newsletter/", "GET"),
        ("/admin/newsletter/settings", "GET"),
        ("/admin/newsletter/campaigns/{campaign_id}", "GET"),
        ("/admin/newsletter/segments", "GET"),
        ("/admin/newsletter/subscribers", "GET"),
        ("/admin/newsletter/suppressions", "GET"),
        ("/admin/newsletter/import", "GET"),
        ("/api/newsletter/imports", "POST"),
    } <= routes
    perms = {
        i.url: set(i.permissions)
        for i in host_app.state.sm.menu_registry.all_items
        if i.key.startswith("newsletter.")
    }
    assert perms == {
        "/admin/newsletter/": {"newsletter.view"},
        "/admin/newsletter/segments": {"newsletter.view"},
        "/admin/newsletter/subscribers": {"newsletter.view", "records.view"},
        "/admin/newsletter/suppressions": {"newsletter.manage"},
        "/admin/newsletter/import": {"newsletter.manage"},
        "/admin/newsletter/settings": {"newsletter.manage"},
    }
    limit = get_body_limits(host_app).limit_for("POST", "/api/newsletter/imports")
    assert limit is not None and limit > host_app.state.sm.settings.max_request_body_bytes


@pytest.mark.asyncio(loop_scope="session")
async def test_only_the_newsletter_mirror_subscribes_to_record_events(readonly_booted_host):
    """Evidence for GH #157: only SubscriptionChanged and search's O(1) outbox listen inline."""
    from sm_records.contracts import events

    app = readonly_booted_host
    assert app.state.migration["is_current"]
    assert _module_names(app) >= REPO_MODULES
    bus = app.state.sm.event_bus
    listeners = {
        name
        for name in events.__all__
        if bus._emitter.listeners(bus._event_key(getattr(events, name)))
    }
    assert listeners == {
        "SubscriptionChanged",
        "RecordCreated",
        "RecordUpdated",
        "RecordTrashed",
        "RecordRestored",
        "RecordPurged",
        "RecordTypeChanged",
        "RecordTypeDeleted",
        "RecordTypeMoved",
    }


@pytest.mark.asyncio
async def test_images_object_intents_work_in_the_real_app(
    migrated_sqlite_template, tmp_path, monkeypatch
):
    """Overlapping host boots isolate env, ``main``, images globals, and crypto providers."""
    import os
    from types import ModuleType

    from host_harness import boot_host_app
    from sm_ai.core import crypto as ai_crypto
    from sm_images.core.notifications import runtime as images_notifications
    from sm_images.core.storage import intents
    from sm_images.models import ObjectIntent
    from sm_images.pipeline import runtime as images_runtime
    from sm_workflows.core import secret as workflows_secret
    from sqlalchemy import select

    sentinel_main = ModuleType("main")
    monkeypatch.setenv("SM_DATABASE_URL", "sqlite+aiosqlite:///sentinel.db")
    monkeypatch.setitem(sys.modules, "main", sentinel_main)
    key = "images/default/boot-check"
    dir_a, dir_b = tmp_path / "a", tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    async with boot_host_app(migrated_sqlite_template, dir_a, SM_SECRET_KEY="outer-key") as app_a:
        factory_a = intents._default_factory
        runtime_a = images_runtime._runtime
        app_ref_a = images_notifications._app_ref
        ai_provider_a = ai_crypto._secret_provider
        wf_provider_a = workflows_secret._provider
        assert factory_a is app_a.state.sm.db.session_factory and runtime_a is not None
        assert wf_provider_a is not None and wf_provider_a() == "outer-key"
        async with boot_host_app(
            migrated_sqlite_template, dir_b, SM_SECRET_KEY="inner-key"
        ) as app_b:
            assert os.environ["SM_DATABASE_URL"] == "sqlite+aiosqlite:///sentinel.db"
            assert sys.modules["main"] is sentinel_main
            assert intents._default_factory is app_b.state.sm.db.session_factory
            assert workflows_secret._provider is not None
            assert workflows_secret._provider() == "inner-key"
            async with intents.object_intent([key]):
                pass
            async with app_b.state.sm.db.session_factory() as session:
                assert key in list((await session.execute(select(ObjectIntent.key))).scalars())
        assert intents._default_factory is factory_a
        assert images_runtime._runtime is runtime_a
        assert images_notifications._app_ref is app_ref_a
        assert ai_crypto._secret_provider is ai_provider_a
        assert workflows_secret._provider is wf_provider_a
        assert workflows_secret._provider() == "outer-key"
    assert os.environ["SM_DATABASE_URL"] == "sqlite+aiosqlite:///sentinel.db"
    assert sys.modules["main"] is sentinel_main


@pytest.mark.asyncio(loop_scope="session")
async def test_images_public_page_is_not_shadowed_by_another_route(readonly_booted_host):
    """``/images/c/{slug}`` must match images' route before any catch-all."""
    matched = None
    for route in iter_route_contexts(readonly_booted_host.routes):
        if route.path and compile_path(route.path)[0].match("/images/c/some-slug"):
            matched = route.path
            break
    assert matched == "/images/c/{slug}"


@pytest.mark.asyncio(loop_scope="session")
async def test_newsletter_public_routes_bypass_auth(readonly_booted_host, monkeypatch):
    from host_harness import allow_setup_complete
    from httpx import ASGITransport, AsyncClient

    app = readonly_booted_host
    allow_setup_complete(app, monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost", follow_redirects=False
    ) as client:
        unsub = await client.get("/newsletter/u/test")
        pixel = await client.get("/newsletter/o/x.1.1.AAAA.gif")
        click = await client.get("/newsletter/c/test/1")
    assert unsub.status_code == 200
    assert unsub.headers["content-type"].startswith("text/html")
    assert pixel.status_code == 200
    assert pixel.headers["content-type"] == "image/gif"
    assert click.status_code == 404


def test_no_module_imports_the_deprecated_settings_shim():
    """Fresh interpreter check that no module imports ``settings.registration`` (#273)."""
    code = (
        "import sys; sys.path.insert(0, 'host'); "
        "import records_collections; "
        "from simple_module_hosting import Settings, create_app; "
        "create_app(Settings(_env_file=None, environment='testing'))"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-W",
            "error:settings.registration is deprecated:DeprecationWarning",
            "-c",
            code,
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
