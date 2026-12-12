"""Notifications module: an inbox and email delivery with per-user preferences."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import logging
import weakref
from pathlib import Path

from fastapi import APIRouter, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.eventing.events import EventBus
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_core.web.rate_limit import RateLimitRegistry, RateLimitRule

from sm_notifications.core import constants

_VERSION = importlib.metadata.version(constants.DISTRIBUTION)
logger = logging.getLogger(__name__)
_UNSUBSCRIBE_RATES = {"GET": "60/minute", "POST": "300/minute"}


class NotificationsModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.VIEW_PREFIX,
        admin_view_prefix=constants.ADMIN_VIEW_PREFIX,
        depends_on=list(constants.DEPENDS_ON),
        version=_VERSION,
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_notifications.core import crypto
        from sm_notifications.core.settings import (
            NotificationsServices,
            NotificationsSettings,
            current_origin,
            install,
            origin_of,
        )

        register_module_settings(
            app,
            constants.PACKAGE,
            NotificationsSettings,
            lambda s: install(
                NotificationsServices(settings=s, public_origin=origin_of(app) or current_origin())
            ),
        )

        from sm_notifications.core.tokens import host_secret

        app_ref = weakref.ref(app)

        def _live_secret() -> str:
            live = app_ref()
            return host_secret(live) if live is not None else ""

        crypto.attach_app(_live_secret, lambda: app_ref() is not None)

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            list(constants.PERMISSIONS),
            label_key=constants.PERM_GROUP_KEY,
        )
        for role in constants.DEFAULT_ADMIN_ROLES:
            registry.map_role(role, list(constants.PERMISSIONS))

    def register_menu_items(self, registry: MenuRegistry) -> None:
        # For any signed-in user: no permission, no role.
        registry.add(
            MenuItem(
                key=constants.MENU_KEY,
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.VIEW_URL,
                icon=constants.MENU_ICON,
                order=constants.MENU_ORDER,
                section=MenuSection.SIDEBAR,
                requires_auth=True,
            )
        )
        registry.add(
            MenuItem(
                key=constants.MENU_ADMIN_KEY,
                label=constants.MENU_ADMIN_LABEL,
                label_key=constants.MENU_ADMIN_LABEL_KEY,
                url=constants.ADMIN_DELIVERIES_URL,
                icon=constants.MENU_ADMIN_ICON,
                group=constants.MENU_ADMIN_GROUP,
                order=constants.MENU_ADMIN_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                permissions=[constants.PERM_VIEW],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        """The JSON API; every write needs the CSRF token."""
        from fastapi import Depends
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from sm_notifications.web.endpoints.admin_api import read_router as admin_reads
        from sm_notifications.web.endpoints.admin_api import write_router as admin_writes
        from sm_notifications.web.endpoints.inbox_api import list_notifications
        from sm_notifications.web.endpoints.inbox_api import router as inbox
        from sm_notifications.web.endpoints.inbox_api import write_router as inbox_writes
        from sm_notifications.web.endpoints.preferences_api import router as preferences
        from sm_notifications.web.endpoints.push_api import read_router as push_reads
        from sm_notifications.web.endpoints.push_api import write_router as push_writes
        from sm_notifications.web.endpoints.unsubscribe import router as unsubscribe
        from sm_notifications.web.endpoints.views import router as views

        csrf = [Depends(RequiresCsrf())]
        # Register admin, push and preferences endpoints before the inbox router.
        api_router.include_router(admin_reads)
        api_router.include_router(admin_writes, dependencies=csrf)
        api_router.include_router(push_reads)
        api_router.include_router(push_writes, dependencies=csrf)
        api_router.include_router(preferences, dependencies=csrf)
        api_router.add_api_route("", list_notifications, methods=["GET"])
        api_router.include_router(inbox)
        api_router.include_router(inbox_writes, dependencies=csrf)
        view_router.include_router(views)
        view_router.include_router(unsubscribe)

    def register_public_routes(self, registry: PublicRouteRegistry) -> None:
        """One-click email unsubscribe links and the push service worker are public."""
        for method, rate in _UNSUBSCRIBE_RATES.items():
            registry.add_prefix(constants.UNSUBSCRIBE_PREFIX, methods={method}, rate=rate)
        registry.add_prefix(constants.PUSH_SW_URL, methods={"GET"})

    def register_rate_limits(self, registry: RateLimitRegistry) -> None:
        """Apply the same per-IP rate limits to signed-in and anonymous unsubscribe requests."""
        for method, rate in _UNSUBSCRIBE_RATES.items():
            registry.add_prefix(
                constants.UNSUBSCRIBE_PREFIX,
                RateLimitRule(rate, key="ip", methods=frozenset({method})),
            )

    def register_admin_routes(self, admin_router: APIRouter) -> None:
        from sm_notifications.web.endpoints.admin_views import router as admin_views

        admin_router.include_router(admin_views)

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None = None) -> None:
        """A deleted user's or tenant's rows go with them (web process only: the handlers
        open sessions from the app's database)."""
        if app is None:
            return
        from sm_notifications.core import teardown

        teardown.subscribe(bus, app)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    async def on_startup(self, app: FastAPI) -> None:
        from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider
        from sm_realtime.contracts import ChannelSpec, register_channel

        from sm_notifications.core import live, tenancy
        from sm_notifications.core.settings import get_app_services, origin_of, register_live_app
        from sm_notifications.web.shared_props import notifications_shared_props

        services = get_app_services(app)
        services.public_origin = origin_of(app)
        if not services.public_origin:
            logger.warning(
                "notifications: no public_base_url is configured; email links will be relative"
            )
        register_live_app(app)
        tenancy.configure(app)
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)
        register_channel(app, ChannelSpec(name=constants.CHANNEL_NAME, authorize=live.own_key))
        register_inertia_shared_provider(app, notifications_shared_props)
