"""The real host's registry renders the agreed menu hierarchy and translates every entry."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from simple_module_core.localization.i18n import Translator
from simple_module_core.web.menu import MenuItem, MenuRegistry
from simple_module_hosting.boot._menu_checks import check_menu_structure
from sm_records.web.menu import MenuType, type_menu_items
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


_OUR_PACKAGES, _OUR_NAMESPACES = _repo_entry_points()


@pytest.fixture(scope="module")
def registry(host_app):
    return host_app.state.sm.menu_registry


def _admin_request() -> Request:
    return Request({"type": "http", "state": {"user": object(), "resolved_permissions": {"*"}}})


async def _items(registry):
    return [
        *await registry.collect_provider_items(_admin_request()),
        *type_menu_items([MenuType("company", "Companies", None, [])]),
    ]


async def _ours(app) -> list[MenuItem]:
    registry = MenuRegistry()
    for module in app.state.sm.modules:
        if type(module).__module__.split(".")[0] in _OUR_PACKAGES:
            module.register_menu_items(registry)
    return [*registry.all_items, *await registry.collect_provider_items(_admin_request())]


async def _translated_menu(app, locale: str) -> list[dict]:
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


async def test_admin_target_layout(registry):
    extra = await _items(registry)
    menus = registry.get_for_user(
        is_authenticated=True,
        roles=["admin"],
        permissions=sorted({p for item in [*registry.all_items, *extra] for p in item.permissions}),
        extra_items=extra,
    )
    sidebar = menus["sidebar"]
    assert [i["label"] for i in sidebar if not i["groupKey"]] == [
        "Dashboard",
        "Notifications",
        "Assistant",
        "My approvals",
        "My registrations",
        "Analytics",
    ]
    assert [
        (i["key"], [c["label"] for c in i["children"]])
        for i in sidebar
        if i["groupKey"] == "content"
    ] == [
        ("news.articles", ["Categories", "Trash"]),
        ("pagebuilder.pages", ["Site layout", "Media library", "Import / Export"]),
        ("file_storage.files", []),
    ]
    assert [
        (i["key"], [c["label"] for c in i["children"]])
        for i in sidebar
        if i["groupKey"] == "engagement"
    ] == [
        ("newsletter.campaigns", ["Segments", "Subscribers", "Suppressions", "Import", "Settings"]),
        (
            "events.calendar",
            ["Events", "Calendars", "Reminders", "Event categories", "Import events"],
        ),
    ]
    assert [i["label"] for i in sidebar if i["groupKey"] == "organisation"] == [
        "Organisations",
        "Members",
        "Organisation settings",
        "Billing",
    ]
    admin = menus["adminSidebar"]
    assert [
        (i["label"], [c["label"] for c in i["children"]]) for i in admin if i["groupKey"] == "data"
    ] == [("All record types", ["Companies"]), ("Image collections", [])]
    assert [
        i["label"]
        for i in admin
        if i["key"] in {"workflows.workflows", "search.index", "ai.settings"}
    ] == ["Workflows", "Search index", "AI"]
    by_key = {i["key"]: (section, i) for section, rows in menus.items() for i in rows}
    for key in ("workflows.workflows", "search.index", "ai.settings"):
        section, item = by_key[key]
        assert (section, item["groupKey"]) == ("adminSidebar", "system")
    assert by_key["billing.platform"][0] == "adminSidebar"
    assert by_key["billing.platform"][1]["groupKey"] == "access"
    assert by_key["ai.settings"][1]["url"] == "/admin/ai/"


async def test_no_sm037_including_provider_items(registry):
    combined = MenuRegistry()
    combined.add_many([*registry.all_items, *await _items(registry)])
    assert check_menu_structure(registry) == []
    assert check_menu_structure(combined) == []
    keys = [item.key for item in combined.all_items]
    assert all(keys) and len(keys) == len(set(keys))


async def test_manage_only_newsletter_reader_keeps_accessible_children(registry):
    menus = registry.get_for_user(is_authenticated=True, permissions=["newsletter.manage"])
    campaign = next(item for item in menus["sidebar"] if item["key"] == "newsletter.campaigns")
    assert campaign["url"] == "/admin/newsletter/suppressions"
    assert [c["label"] for c in campaign["children"]] == ["Suppressions", "Import", "Settings"]
    assert all(c["groupKey"] == "engagement" for c in campaign["children"])


async def test_every_repo_menu_entry_is_translatable(host_app):
    items = await _ours(host_app)
    assert len(items) == 34
    missing = [i.label for i in items if not i.label_key.startswith(_OUR_NAMESPACES)]
    assert not missing, f"menu items without a module label_key: {missing}"
    registry = MenuRegistry()
    assert all(not i.group_key for i in items)
    assert all(registry.resolve_group(i) is not None for i in items if i.group)
    t = Translator(host_app.state.sm.i18n_registry, locale="de", default_locale="en").t
    keys = {k for i in items for k in (i.label_key, i.group_key) if k}
    assert {k for k in keys if t(k) == k} == set()


async def test_german_and_english_sidebars(host_app):
    de_menu = await _translated_menu(host_app, "de")
    labels = {(e["url"], e["label"]) for e in de_menu}
    assert ("/pagebuilder/", "Seiten") in labels
    assert ("/pagebuilder/media", "Mediathek") in labels
    assert ("/pagebuilder/content", "Import / Export") in labels
    assert ("/admin/news/", "Artikel") in labels
    assert ("/admin/ai/", "KI") in labels
    assert ("/analytics/", "Analysen") in labels
    assert ("/admin/images/", "Bildersammlungen") in labels
    assert ("/admin/newsletter/", "Kampagnen") in labels
    assert ("/admin/realtime/", "Echtzeitdiagnose") in labels
    assert {"Inhalte", "Engagement", "Daten", "Zugriff", "System"} <= {e["group"] for e in de_menu}
    en_shipped = {(e["url"], e["label"]) for e in await _translated_menu(host_app, "en")}
    assert {(i.url, i.label) for i in await _ours(host_app)} <= en_shipped


async def test_my_registrations_is_absent_on_a_host_without_events(monkeypatch):
    import sys

    from simple_module_hosting import Settings, create_app
    from sm_records.core import constants

    monkeypatch.setitem(sys.modules, "sm_events", None)
    for name in [n for n in sys.modules if n.startswith("sm_events.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.delitem(sys.modules, "sm_records.integrations.events.registration", raising=False)
    # Explicit entry-point selectors filter before import, avoiding strict failure on sm_events.
    host = create_app(
        Settings(
            modules_enabled=["ep:settings", "ep:records"],
            environment="testing",
            _env_file=None,
        )
    )
    assert all(type(m).__module__.split(".")[0] != "sm_events" for m in host.state.sm.modules)
    assert constants.MENU_MINE_URL not in {item.url for item in await _ours(host)}
