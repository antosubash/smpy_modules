"""Billing — plans, subscriptions and payment for tenants.

Plugs into the seams ``simple_module_tenants`` exposes and changes none of
them: it installs ``PlanEntitlements`` as ``app.state.tenants.entitlements``
(so the seat limit ``tenants`` already enforces comes from the tenant's plan),
reacts to membership events to keep per-seat quantities in step, drives
``TenantService.set_status`` when a subscription stops being paid, and cancels
a deleted tenant's subscription (``sm_billing.subscriptions.deletion.teardown``).
"""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import logging
import weakref
from pathlib import Path
from typing import TYPE_CHECKING

from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sm_billing.core import constants as c
from sm_billing.core import notifications as _notifications  # noqa: F401 - registers kinds at import time

if TYPE_CHECKING:
    from fastapi import APIRouter, FastAPI
    from simple_module_core.access.permissions import PermissionRegistry
    from simple_module_core.eventing.events import EventBus
    from simple_module_core.web.public_routes import PublicRouteRegistry

logger = logging.getLogger(__name__)

_VERSION = importlib.metadata.version("simple_module_billing")


class BillingModule(ModuleBase):
    meta = ModuleMeta(
        name=c.MODULE_NAME,
        route_prefix=c.ROUTE_PREFIX_API,
        view_prefix=c.VIEW_PREFIX,
        admin_view_prefix=c.ADMIN_VIEW_PREFIX,
        depends_on=[c._MODULE_TENANTS, c._MODULE_SETTINGS],
        optional_depends_on=[c._MODULE_REALTIME, c._MODULE_NOTIFICATIONS],
        version=_VERSION,
        i18n_audience="admin",
        # The framework API version (1.0.0) is decoupled from the framework
        # package version (0.0.x) — this range is correct as written.
        requires_framework=">=1.0,<2.0",
    )

    def locale_dirs(self) -> dict[str, Path]:
        """Where the console's own strings live, for the host's i18n registry.

        ``importlib.resources.files`` rather than ``__file__``: the JSON ships
        inside the wheel (hatch packages every file under ``sm_billing``), so a
        host that pip-installed billing resolves it through the package. The
        directory has no ``__init__.py``; it is joined, never imported.
        """
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {c.LOCALE_NAMESPACE: base}

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_billing.core import crypto
        from sm_billing.core.services import BillingServices
        from sm_billing.core.settings import BillingSettings

        register_module_settings(
            app, c.PACKAGE, BillingSettings, lambda s: BillingServices(settings=s)
        )

        # Encrypt under the secret the running app holds (hosts may inject it
        # programmatically). Through a weakref: the provider is process-global
        # and a strong closure would keep discarded test apps alive.
        app_ref = weakref.ref(app)

        def _live_secret() -> str:
            live_app = app_ref()
            sm = getattr(getattr(live_app, "state", None), "sm", None)
            return getattr(getattr(sm, "settings", None), "secret_key", "") or ""

        crypto.attach_app(_live_secret, lambda: app_ref() is not None)

        # Here, at construction, so consumers can define meters in their own
        # ``on_startup`` whatever order the modules start in.
        from sm_billing.metering.registry import MeterRegistry

        setattr(app.state, c.METERS_STATE_ATTR, MeterRegistry())

    def register_exception_handlers(self, app: FastAPI) -> None:
        from sm_billing.core.errors import install_exception_handlers

        install_exception_handlers(app)

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            c.MODULE_NAME,
            [c.PERM_VIEW, c.PERM_MANAGE, c.PERM_PLATFORM_VIEW, c.PERM_PLATFORM_MANAGE],
        )
        registry.map_role(c.ROLE_TENANT_OWNER, [c.PERM_VIEW, c.PERM_MANAGE])
        registry.map_role(c.ROLE_TENANT_ADMIN, [c.PERM_VIEW])

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add_many(
            [
                MenuItem(
                    key=c.MENU_KEY,
                    group=c.MENU_GROUP,
                    label=c.MENU_LABEL,
                    label_key=c.MENU_LABEL_KEY,
                    url=c.MENU_URL,
                    icon=c.MENU_ICON,
                    order=c.MENU_ORDER,
                    section=MenuSection.SIDEBAR,
                    permissions=[c.PERM_VIEW],
                ),
                MenuItem(
                    key=c.ADMIN_MENU_KEY,
                    label=c.ADMIN_MENU_LABEL,
                    label_key=c.MENU_LABEL_KEY,
                    url=c.ADMIN_MENU_URL,
                    icon=c.MENU_ICON,
                    order=c.MENU_ORDER,
                    section=MenuSection.ADMIN_SIDEBAR,
                    permissions=[c.PERM_PLATFORM_VIEW],
                    group=c.ADMIN_MENU_GROUP,
                ),
            ]
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from sm_billing.web.endpoints import routers

        routers.include(api_router, view_router)

    def register_admin_routes(self, admin_router: APIRouter) -> None:
        from sm_billing.web.endpoints import routers

        routers.include_admin(admin_router)

    def register_public_routes(self, registry: PublicRouteRegistry) -> None:
        # Stripe calls this unauthenticated; the signature is the auth.
        registry.add_exact(c.WEBHOOK_PATH, methods={"POST"})

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None = None) -> None:
        if app is None:
            return
        from sm_billing.core import live
        from sm_billing.subscriptions import seats
        from sm_billing.subscriptions.deletion import tenant_deleted

        seats.subscribe(bus, app)
        live.subscribe(bus, app)
        tenant_deleted.subscribe(bus, app)

    async def on_startup(self, app: FastAPI) -> None:
        from sm_billing.core import startup

        await startup.run(app)

    async def on_shutdown(self, app: FastAPI) -> None:
        """Stop the reconcile loop and the usage sweeper — the host's lifespan
        calls this directly."""
        from sm_billing.core import startup

        await startup.stop_reconcile(app)
        await startup.stop_usage_sweeper(app)
