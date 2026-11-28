"""Smoke tests: the demo host boots and mounts its modules.

These catch wiring breaks (missing dependency, entry point typo, route
prefix collision) that module-level tests can't see because they build a
minimal app instead of the real host.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import re
import subprocess
import sys
import tomllib
from importlib.metadata import entry_points
from importlib.util import find_spec
from pathlib import Path

import pytest
from fastapi.routing import iter_route_contexts
from simple_module_hosting import Settings, create_app

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

# What ``main.py`` imports before ``create_app``, imported here for the same
# reason: the records module seals its collection registry in the first app it
# builds, and ``booted_host`` imports ``main`` after the fixtures above built one.
import records_collections  # noqa: E402, F401


@pytest.fixture(scope="module")
def app():
    return create_app(Settings())


def test_app_boots(app):
    assert app is not None


def _module_names(app) -> set[str]:
    """Booted modules live on the framework's Services container."""
    return {m.meta.name for m in app.state.sm.modules}


def test_core_modules_registered(app):
    assert {"Auth", "Users", "Dashboard", "Permissions"} <= _module_names(app)


def test_openapi_schema_generates(app):
    schema = app.openapi()
    assert schema["openapi"].startswith("3.")


def test_pagebuilder_registered(app):
    assert "PageBuilder" in _module_names(app)


def _route_paths(app) -> set[str]:
    """Every path the app serves, view routes included.

    Not ``app.routes``: since FastAPI 0.141 ``include_router`` wraps the
    sub-router in one lazily-resolved ``_IncludedRouter`` with no ``path``.
    Not the OpenAPI schema: since framework 0.0.37 view routers are included
    with ``include_in_schema=False``, so the schema lists only ``/api/...``
    (#186).
    ``iter_route_contexts`` ships with the FastAPI 0.141 every lock here
    resolves, so it is imported unguarded.
    """
    return {r.path for r in iter_route_contexts(app.routes) if r.path}


def test_pagebuilder_routes_mounted(app):
    paths = _route_paths(app)
    assert "/api/pagebuilder/pages" in paths
    assert "/pagebuilder/media" in paths


def test_ai_registered(app):
    assert "Ai" in _module_names(app)


def test_ai_routes_mounted(app):
    # Only /api/... paths, which stay in the OpenAPI schema on every framework.
    paths = set(app.openapi()["paths"])
    assert "/api/ai/settings" in paths
    assert "/api/ai/test" in paths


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


# Every distributable module in this repo. The subscriber check below is only
# evidence if each of them is booted, so it asserts that first.
REPO_MODULES = _repo_module_names()


@pytest.fixture
def booted_host(migrated_db, monkeypatch):
    """The demo host's own ``main:app``, against a migrated database of its own.

    Imported fresh with ``SM_DATABASE_URL`` pointing at ``tmp_path``, and
    taken back out of ``sys.modules`` afterwards, so neither the developer's
    ``host/app.db`` nor another test's import is involved.
    """
    url = f"sqlite+aiosqlite:///{migrated_db}"
    monkeypatch.setenv("SM_DATABASE_URL", url)
    sys.modules.pop("main", None)
    try:
        yield importlib.import_module("main").app
    finally:
        sys.modules.pop("main", None)


def test_only_the_newsletter_mirror_subscribes_to_record_events(booted_host):
    """The evidence behind GH #157's "leave publishing inline" call.

    Record events publish at commit, inside the request, so whatever subscribes
    adds its time to every record write's response. Today only
    ``SubscriptionChanged`` has a listener: the newsletter suppression mirror,
    which hears subscriber status transitions (signup, confirm, unsubscribe),
    not every record write. It does one indexed read and one upsert in its own
    session after records' commit and swallows its own failures, which is the
    "cheap" this asks for. A publish with no listener returns before gathering
    anything. When this fails, a module started listening: check that its
    handler is cheap, or hands its work off, before updating the expectation.

    Read inside the host's lifespan, since a module may subscribe from
    ``on_startup`` as well as from ``register_event_handlers``. ``_emitter`` is
    read because ``EventBus`` has no public way to list listeners.
    """
    from sm_records.contracts import events

    app = booted_host

    async def listening_inside_lifespan() -> set[str]:
        async with app.router.lifespan_context(app):
            assert app.state.migration["is_current"]
            assert _module_names(app) >= REPO_MODULES
            bus = app.state.sm.event_bus
            return {
                name
                for name in events.__all__
                if bus._emitter.listeners(bus._event_key(getattr(events, name)))
            }

    assert asyncio.run(listening_inside_lifespan()) == {"SubscriptionChanged"}


def test_images_object_intents_work_in_the_real_app(booted_host):
    """``on_startup`` hands images the host's session factory, so a handler's
    bare ``object_intent(keys)`` writes to the host database."""
    from sm_images.core.storage.intents import object_intent, use_session_factory
    from sm_images.models import ObjectIntent
    from sqlalchemy import select

    app = booted_host

    async def write_and_read() -> list[str]:
        async with app.router.lifespan_context(app):
            async with object_intent(["images/default/boot-check"]):
                pass
            async with app.state.sm.db.session_factory() as session:
                return list((await session.execute(select(ObjectIntent.key))).scalars())

    try:
        assert "images/default/boot-check" in asyncio.run(write_and_read())
    finally:
        use_session_factory(None)


def test_images_public_page_is_not_shadowed_by_another_route(booted_host):
    """``/images/c/{slug}`` is mounted at the app root during the lifespan. Walk
    the routes in registration order, as Starlette does: the first that matches
    must be images' own, not a catch-all (a pagebuilder slug route, a locale
    prefix) registered before it."""
    from starlette.routing import compile_path

    app = booted_host

    async def first_match() -> str | None:
        async with app.router.lifespan_context(app):
            for route in iter_route_contexts(app.routes):
                if route.path and compile_path(route.path)[0].match("/images/c/some-slug"):
                    return route.path
        return None

    assert asyncio.run(first_match()) == "/images/c/{slug}"


def test_no_module_imports_the_deprecated_settings_shim():
    """``settings.registration`` warns on import and goes away in 0.1.0 (#273).

    Fresh interpreter: an earlier test may already have imported the shim, and
    a module imports it only once, so the warning would not fire again here.
    """
    code = (
        "import sys; sys.path.insert(0, 'host'); "
        "import records_collections; "
        "from simple_module_hosting import Settings, create_app; "
        "create_app(Settings())"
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


def _deprecated_framework_paths() -> set[str]:
    """Deprecated paths declared by the framework's entry-point modules."""
    declaration = re.compile(r'deprecated_module\(\s*"([\w.]+)"')
    packages = {entry.value.split(".")[0] for entry in entry_points(group="simple_module")}
    paths = set()
    for package in packages:
        for path in Path(find_spec(package).origin).parent.rglob("*.py"):
            paths.update(declaration.findall(path.read_text()))
    return paths


def test_deprecated_path_scan_detects_a_declared_alias(tmp_path, monkeypatch):
    from types import SimpleNamespace

    package = tmp_path / "example"
    package.mkdir()
    init = package / "__init__.py"
    init.write_text('deprecated_module("example.legacy", use="example.current")\n')
    monkeypatch.setattr(
        sys.modules[__name__],
        "entry_points",
        lambda **_: [SimpleNamespace(value="example.module:Module")],
    )
    monkeypatch.setattr(sys.modules[__name__], "find_spec", lambda _: SimpleNamespace(origin=init))
    assert _deprecated_framework_paths() == {"example.legacy"}


def test_nothing_imports_a_deprecated_framework_path():
    """The boot test above misses imports made later, inside a function: the
    worker's settings load, billing's live check and records' CLI (#273). A
    published module's range is ``<0.1``, so an alias the framework removes
    (most go in 0.0.46) would break it for every host on the newer build. Tests
    count too: they go red on the same bump.
    """
    deprecated = _deprecated_framework_paths()
    # Framework 0.0.50 removed the remaining module aliases; an empty set is valid.
    offenders = []
    for path in [
        *REPO.glob("modules/*/*/**/*.py"),
        *REPO.glob("host/**/*.py"),
        *REPO.glob("scripts/*.py"),
    ]:
        if "versions" in path.parts or path.name == Path(__file__).name:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            else:
                continue
            if deprecated.intersection(names):
                offenders.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert offenders == []
