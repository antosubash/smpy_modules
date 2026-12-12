"""AI module — model tier resolution, agent runtime, thread store, and settings UI.

Consuming modules register agents via ``sm_ai.contracts.register_agent`` or call
inline helpers via ``resolve_model`` / ``resolve_embedder`` / ``call``. Server-side
threads live in ``ai_threads`` and ``ai_messages`` behind the fail-closed tenancy guard.
"""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import logging
import os
import weakref
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.admin_surface import AdminSurface
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sm_ai.core import constants
from sm_ai.core import notifications as _notifications  # noqa: F401 - register kinds at import time

_VERSION = importlib.metadata.version("simple_module_ai")
logger = logging.getLogger(__name__)


class AiModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        # The legacy router only redirects; the screen belongs to the admin surface.
        view_prefix=constants.LEGACY_VIEW_PREFIX,
        admin=AdminSurface(
            prefix=constants.VIEW_PREFIX,
            routes="sm_ai.web.endpoints.views:router",
            menu_group=constants.MENU_GROUP,
        ),
        depends_on=[constants._MODULE_SETTINGS],
        optional_depends_on=[constants._MODULE_NOTIFICATIONS],
        version=_VERSION,
        i18n_audience="admin",
        # The framework API version (1.0.0) is decoupled from the framework
        # package version (0.0.x) — this range is correct as written.
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_ai.core import crypto, services
        from sm_ai.core.settings import AiSettings

        # Before #124 these seeded unset fields; now they are dead, and a
        # deployment that relied on them silently runs on the defaults.
        dead = sorted(k for k in os.environ if k.startswith("SM_AI_"))
        if dead:
            logger.warning(
                "Ignoring %s: the AI module reads no environment variables. "
                "Set them on /admin/ai/ or with scripts/set_setting.py "
                "(see the ai operations docs).",
                ", ".join(dead),
            )

        # The factory installs the instance in the module-global holder AND
        # returns it for app.state.sm_ai — one shared object, so hydration and
        # hot reload (which assign .settings on it) are visible to contracts.
        register_module_settings(
            app,
            constants.PACKAGE,
            AiSettings,
            lambda s: services.install(services.AiServices(settings=s)),
            # The generic Settings screen links to /admin/ai/ and refuses writes
            # (#164): a second editor would skip the provider and base-URL
            # checks, the embedding_dim bound and key encryption.
            manage_url=constants.MENU_URL,
        )

        # Hosts may inject ``secret_key`` programmatically
        # (``create_app(settings=...)``) rather than via env/.env; crypto must
        # encrypt under the secret the running app actually holds or stored
        # keys become unreadable. app.state.sm is assigned after this phase,
        # so resolve lazily — through a weakref, because the provider is a
        # process-global and a strong closure would keep a discarded app's
        # whole object graph alive (app-factory test suites build many).
        app_ref = weakref.ref(app)

        def _live_secret() -> str:
            live_app = app_ref()
            if live_app is None:
                return ""
            sm = getattr(live_app.state, "sm", None)
            return getattr(getattr(sm, "settings", None), "secret_key", "") or ""

        crypto.set_secret_provider(_live_secret)

    async def on_startup(self, app: FastAPI) -> None:
        """Configure tenancy + fail-closed ORM guard, register billing meter, and wire UI props.

        Billing is optional: without it nothing is metered (see ``metering``).
        """
        from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider

        from sm_ai.core import notifications, services, tenancy
        from sm_ai.metering import requests as metering
        from sm_ai.web.shared_props import ai_shared_props

        tenancy.configure(app)
        notifications.configure_app(app)
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)
        if (session_factory := getattr(db, "session_factory", None)) is not None:
            services.get_app_services(app).session_factory = session_factory
        metering.register_meter(app)
        register_inertia_shared_provider(app, ai_shared_props)

    def locale_dirs(self) -> dict[str, Path]:
        """Console strings, resolved through the package so a wheel install works."""
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(constants.MODULE_NAME, [constants.PERM_MANAGE])

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key=constants.MENU_KEY,
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.MENU_URL,
                icon=constants.MENU_ICON,
                order=constants.MENU_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                group=constants.MENU_GROUP,
                roles=["admin"],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from sm_ai.web.endpoints.agents import router as agents_router
        from sm_ai.web.endpoints.api import router as api
        from sm_ai.web.endpoints.legacy_views import redirect_view
        from sm_ai.web.endpoints.legacy_views import router as legacy_views
        from sm_ai.web.endpoints.threads import router as threads_router
        from sm_ai.web.endpoints.usage import router as usage_router

        # The write surface can redirect chat_base_url and thereby point the
        # stored provider key at an attacker's server. So the framework's CSRF
        # check runs on every write. The token reaches the screen as the
        # framework's ``csrfToken`` shared prop (#342).
        csrf = [Depends(RequiresCsrf())]
        api_router.include_router(api, dependencies=csrf)
        api_router.include_router(agents_router, dependencies=csrf)
        api_router.include_router(threads_router, dependencies=csrf)
        api_router.include_router(usage_router, dependencies=csrf)
        # An empty path cannot be included through an unprefixed child router.
        view_router.add_api_route("", redirect_view, methods=constants.LEGACY_VIEW_METHODS)
        view_router.include_router(legacy_views)
