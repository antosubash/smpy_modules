"""Webhooks module: tenant-scoped outbound webhooks with HMAC signing and retries."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import weakref
from pathlib import Path

from fastapi import APIRouter, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.eventing.events import EventBus
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sm_webhooks.core import constants

_VERSION = importlib.metadata.version(constants.DISTRIBUTION)


class WebhooksModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        admin_view_prefix=constants.ADMIN_VIEW_PREFIX,
        depends_on=list(constants.DEPENDS_ON),
        i18n_audience="admin",
        version=_VERSION,
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_webhooks.core import crypto
        from sm_webhooks.core.settings import (
            WebhooksServices,
            WebhooksSettings,
            host_secret,
            install,
        )

        register_module_settings(
            app,
            constants.PACKAGE,
            WebhooksSettings,
            lambda s: install(WebhooksServices(settings=s)),
        )

        app_ref = weakref.ref(app)

        def _live_secret() -> str:
            live = app_ref()
            return host_secret(live) if live is not None else ""

        crypto.set_secret_provider(_live_secret)

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            list(constants.PERMISSIONS),
            label_key=constants.PERM_GROUP_KEY,
        )
        for role in constants.DEFAULT_ADMIN_ROLES:
            registry.map_role(role, list(constants.PERMISSIONS))

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key=constants.MENU_ADMIN_KEY,
                label=constants.MENU_ADMIN_LABEL,
                label_key=constants.MENU_ADMIN_LABEL_KEY,
                url=constants.ADMIN_INDEX_URL,
                icon=constants.MENU_ADMIN_ICON,
                group=constants.MENU_ADMIN_GROUP,
                order=constants.MENU_ADMIN_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                permissions=[constants.PERM_VIEW],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        """The JSON API; every write requires a valid CSRF token."""
        from fastapi import Depends
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from sm_webhooks.web.endpoints.admin_api import read_router, write_router

        csrf = [Depends(RequiresCsrf())]
        api_router.include_router(read_router)
        api_router.include_router(write_router, dependencies=csrf)

    def register_admin_routes(self, admin_router: APIRouter) -> None:
        from sm_webhooks.web.endpoints.admin_views import router as admin_views

        admin_router.include_router(admin_views)

    def register_exception_handlers(self, app: FastAPI) -> None:
        from sm_webhooks.core.errors import register_exception_handlers

        register_exception_handlers(app)

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None = None) -> None:
        """Forwards also register in workers (``app is None``), which deliver the outbox."""
        from sm_webhooks.delivery import forward

        forward.subscribe(bus, app)
        if app is None:
            return
        from sm_webhooks.core import teardown

        teardown.subscribe(bus, app)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    async def on_startup(self, app: FastAPI) -> None:
        from sm_webhooks.core import tenancy

        tenancy.configure(app)
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)
