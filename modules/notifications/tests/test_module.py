"""The module's registrations: discovery, permissions, menu entry and settings."""

from __future__ import annotations

from importlib.metadata import entry_points

from simple_module_core.access.permissions import PermissionRegistry, grants
from simple_module_core.web.menu import MenuRegistry
from sm_notifications.core import constants as c
from sm_notifications.core.settings import NotificationsSettings
from sm_notifications.module import NotificationsModule


def test_module_is_discovered_by_entry_point():
    found = {ep.name: ep for ep in entry_points(group="simple_module")}
    assert found["notifications"].value == "sm_notifications.module:NotificationsModule"
    assert found["notifications"].load() is NotificationsModule
    assert NotificationsModule.meta.name == "Notifications"


def test_permission_group_maps_manage_to_admin():
    registry = PermissionRegistry()
    NotificationsModule().register_permissions(registry)
    assert c.PERM_VIEW == "notifications.view"
    assert c.PERM_MANAGE == "notifications.manage"
    assert c.PERM_VIEW in registry.all_permissions
    assert c.PERM_MANAGE in registry.all_permissions
    admin = set(registry.get_permissions_for_roles([c.ROLE_ADMIN], registry.role_map))
    assert grants(admin, c.PERM_VIEW)
    assert grants(admin, c.PERM_MANAGE)
    editor = set(registry.get_permissions_for_roles(["editor"], registry.role_map))
    assert not grants(editor, c.PERM_VIEW)
    assert not grants(editor, c.PERM_MANAGE)


def test_sidebar_entry_is_for_any_signed_in_user():
    menu = MenuRegistry()
    NotificationsModule().register_menu_items(menu)
    items = [i for i in menu.all_items if i.url == "/notifications"]
    assert len(items) == 1
    assert items[0].requires_auth is True
    assert not items[0].permissions
    assert not items[0].roles


def test_admin_sidebar_entry_requires_view_permission():
    from simple_module_core.web.menu import MenuSection

    menu = MenuRegistry()
    NotificationsModule().register_menu_items(menu)
    items = [i for i in menu.all_items if i.url == "/admin/notifications/deliveries"]
    assert len(items) == 1
    assert items[0].section == MenuSection.ADMIN_SIDEBAR
    assert items[0].permissions == [c.PERM_VIEW]
    assert items[0].group == c.MENU_ADMIN_GROUP


def test_wire_names_are_stable():
    assert c.PACKAGE == "sm_notifications"
    assert c.LOCALE_NAMESPACE == "notifications"
    assert c.ROUTE_PREFIX_API == "/api/notifications"
    assert c.VIEW_PREFIX == "/notifications"
    assert c.ADMIN_VIEW_PREFIX == "/admin/notifications"
    assert c.ADMIN_DELIVERIES_URL == "/admin/notifications/deliveries"
    assert (c.QUEUE, c.TASK_DELIVER) == ("notifications", "notifications.deliver")
    assert (c.TASK_DIGEST, c.TASK_PRUNE) == ("notifications.digest", "notifications.prune")
    assert c.CHANNEL_NAME == "notifications"
    assert c.PAGE_INBOX == "Notifications/Inbox"
    assert c.PAGE_PREFERENCES == "Notifications/Preferences"
    assert c.PAGE_DELIVERIES == "Notifications/Deliveries"


def test_settings_defaults():
    s = NotificationsSettings()
    assert (s.retention_days, s.immediate_per_hour, s.digest_hour_utc, s.email_enabled) == (
        90,
        20,
        7,
        True,
    )


async def test_on_startup_warns_when_no_public_origin(caplog, monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from sm_notifications.core import settings as st
    from sm_realtime import contracts as rt

    monkeypatch.setattr(rt, "register_channel", lambda app, spec: None)
    app = FastAPI()
    app.state.sm = SimpleNamespace(settings=SimpleNamespace(public_base_url=""), db=None)
    mod = NotificationsModule()
    mod.register_settings(app)
    try:
        with caplog.at_level("WARNING"):
            await mod.on_startup(app)
        assert "no public_base_url" in caplog.text
    finally:
        st.reset()


def test_unsubscribe_route_is_registered_public_and_rate_limited():
    from simple_module_core.web.public_routes import PublicRouteRegistry
    from simple_module_core.web.rate_limit import RateLimitRegistry

    mod = NotificationsModule()
    pub = PublicRouteRegistry()
    mod.register_public_routes(pub)
    assert pub.matches("GET", f"{c.UNSUBSCRIBE_PREFIX}abc")
    assert pub.matches("POST", f"{c.UNSUBSCRIBE_PREFIX}abc")
    assert not pub.matches("DELETE", f"{c.UNSUBSCRIBE_PREFIX}abc")

    limits = RateLimitRegistry()
    mod.register_rate_limits(limits)
    assert limits.match("GET", f"{c.UNSUBSCRIBE_PREFIX}abc") is not None
    assert limits.match("POST", f"{c.UNSUBSCRIBE_PREFIX}abc") is not None
