"""Every sidebar entry this repo's modules contribute is translatable.

The framework translates ``label_key``/``group_key`` on the server and falls
back to the literal ``label``/``group`` when a key resolves to nothing — so a
missing key never breaks anything, it just leaves one entry English in an
otherwise German console. Only a test that boots the real host and asks the
registry for German notices that.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from simple_module_core.localization.i18n import Translator
from simple_module_core.web.menu import MenuItem, MenuRegistry
from simple_module_hosting import Settings, create_app
from starlette.requests import Request

REPO = Path(__file__).resolve().parents[2]


def _repo_entry_points() -> tuple[set[str], tuple[str, ...]]:
    """Derive package roots and i18n namespaces from ``modules/*/pyproject.toml``."""
    packages: set[str] = set()
    namespaces: list[str] = []
    for path in sorted((REPO / "modules").glob("*/pyproject.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        entries = data.get("project", {}).get("entry-points", {}).get("simple_module", {})
        for ep_name, spec in entries.items():
            packages.add(spec.split(":", 1)[0].split(".", 1)[0])
            namespaces.append(f"{ep_name}.")
    assert packages and namespaces
    return packages, tuple(sorted(namespaces))


# This repo's modules, derived from ``modules/*/pyproject.toml`` entry points —
# the framework's own entries (Users, Settings, …) are its business, not this test's.
_OUR_PACKAGES, _OUR_NAMESPACES = _repo_entry_points()


@pytest.fixture(scope="module")
def app():
    return create_app(Settings(i18n_supported_locales=["en", "de"]))


def _admin_request() -> Request:
    """A request as the layout middleware leaves it for an admin: every permission."""
    return Request({"type": "http", "state": {"user": object(), "resolved_permissions": {"*"}}})


async def _ours(app) -> list[MenuItem]:
    """Ask our modules for their entries again, into a registry of their own.

    Per-request providers included (pagebuilder's Import / Export is one),
    evaluated for an admin.
    """
    registry = MenuRegistry()
    for module in app.state.sm.modules:
        if type(module).__module__.split(".")[0] in _OUR_PACKAGES:
            module.register_menu_items(registry)
    return [*registry.all_items, *await registry.collect_provider_items(_admin_request())]


async def _menu(app, locale: str) -> list[dict]:
    """The sidebar as the framework ships it to an admin in ``locale``."""
    translator = Translator(app.state.sm.i18n_registry, locale=locale, default_locale="en")
    menus = await app.state.sm.menu_registry.get_for_request(
        _admin_request(),
        is_authenticated=True,
        roles=["admin"],
        permissions=sorted({p for i in await _ours(app) for p in i.permissions}),
        translate=translator.t,
    )
    return [
        entry
        for entries in menus.values()
        for item in entries
        for entry in [item, *item["children"]]
    ]


async def test_every_entry_has_a_label_key(app):
    items = await _ours(app)
    # 19 (news retired legacy /admin/search) + records' "My registrations"
    # + newsletter's 6 + chat's 1 + search's 1 + workflows' 2 (runs, My approvals)
    # + realtime's 1 + notifications' 2 (inbox, deliveries) + webhooks' 1.
    assert len(items) == 34
    missing = [i.label for i in items if not i.label_key.startswith(_OUR_NAMESPACES)]
    assert not missing, f"menu items without a module label_key: {missing}"
    registry = MenuRegistry()
    assert all(not i.group_key for i in items)
    assert all(registry.resolve_group(i) is not None for i in items if i.group)


async def test_every_key_resolves(app):
    """A key with no catalogue entry would silently ship the English literal."""
    t = Translator(app.state.sm.i18n_registry, locale="de", default_locale="en").t
    keys = {k for i in await _ours(app) for k in (i.label_key, i.group_key) if k}
    assert {k for k in keys if t(k) == k} == set()


async def test_german_sidebar(app):
    menu = await _menu(app, "de")
    labels = {(e["url"], e["label"]) for e in menu}
    assert ("/pagebuilder/", "Seiten") in labels
    assert ("/pagebuilder/media", "Mediathek") in labels
    assert ("/pagebuilder/content", "Import / Export") in labels
    assert ("/admin/news/", "Artikel") in labels
    assert ("/admin/ai/", "KI") in labels
    assert ("/analytics/", "Analysen") in labels
    assert ("/admin/images/", "Bildersammlungen") in labels
    assert ("/admin/newsletter/", "Kampagnen") in labels
    assert ("/admin/realtime/", "Echtzeitdiagnose") in labels
    assert {"Inhalte", "Engagement", "Daten", "Zugriff", "System"} <= {e["group"] for e in menu}


async def test_english_sidebar_keeps_module_labels(app):
    """The en catalogue's values are the literals the items already carried."""
    shipped = {(e["url"], e["label"]) for e in await _menu(app, "en")}
    assert {(i.url, i.label) for i in await _ours(app)} <= shipped


async def test_my_registrations_is_absent_on_a_host_without_events(monkeypatch):
    import sys

    from sm_records.core import constants

    monkeypatch.setitem(sys.modules, "sm_events", None)
    for name in [n for n in sys.modules if n.startswith("sm_events.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.delitem(sys.modules, "sm_records.integrations.events.registration", raising=False)
    host = create_app(Settings(modules_enabled=["settings", "records"], _env_file=None))
    assert all(type(m).__module__.split(".")[0] != "sm_events" for m in host.state.sm.modules)
    assert constants.MENU_MINE_URL not in {item.url for item in await _ours(host)}
