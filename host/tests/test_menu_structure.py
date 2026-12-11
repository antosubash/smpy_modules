"""The real host's registry renders the agreed menu hierarchy."""

from __future__ import annotations

import pytest
from simple_module_core.web.menu import MenuRegistry
from simple_module_hosting import Settings, create_app
from simple_module_hosting.boot._menu_checks import check_menu_structure
from sm_records.web.menu import MenuType, type_menu_items
from starlette.requests import Request


@pytest.fixture(scope="module")
def registry():
    app = create_app(Settings(_env_file=None))
    return app.state.sm.menu_registry


async def _items(registry):
    request = Request({"type": "http", "state": {"user": object(), "resolved_permissions": {"*"}}})
    # Exercise pagebuilder's real provider and the record provider's pure projection;
    # tenant reads/filtering have separate records integration coverage.
    return [
        *await registry.collect_provider_items(request),
        *type_menu_items([MenuType("company", "Companies", None, [])]),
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
