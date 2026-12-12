"""Workflows module: durable, replayable async workflows on the database and Celery."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import weakref
from pathlib import Path

from fastapi import APIRouter, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.runtime.schedule import ScheduleRegistry
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sm_workflows.core import constants
from sm_workflows.core import notifications as _notifications  # noqa: F401 - register kinds at import time

_VERSION = importlib.metadata.version(constants.DISTRIBUTION)


class WorkflowsModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.ADMIN_VIEW_PREFIX,
        depends_on=list(constants.DEPENDS_ON),
        optional_depends_on=list(constants.OPTIONAL_DEPENDS_ON),
        version=_VERSION,
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            list(constants.PERMISSIONS),
            label_key=constants.PERM_GROUP_KEY,
        )
        for role in constants.DEFAULT_VIEW_ROLES:
            registry.map_role(role, [constants.PERM_VIEW])
        for role in constants.DEFAULT_ADMIN_ROLES:
            registry.map_role(role, [constants.PERM_MANAGE, constants.PERM_RESUME])

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key=constants.MENU_KEY,
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.ADMIN_VIEW_URL,
                icon=constants.MENU_ICON,
                group=constants.MENU_GROUP,
                order=constants.MENU_ORDER,
                section=MenuSection.ADMIN_SIDEBAR,
                permissions=[constants.PERM_VIEW],
            )
        )
        registry.add(
            MenuItem(
                key=constants.MENU_INBOX_KEY,
                label=constants.MENU_INBOX_LABEL,
                label_key=constants.MENU_INBOX_LABEL_KEY,
                url=constants.INBOX_VIEW_PATH,
                icon=constants.MENU_ICON,
                order=constants.MENU_INBOX_ORDER,
                section=MenuSection.SIDEBAR,
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        """The admin console: Inertia views, JSON reads, and CSRF-checked actions."""
        from fastapi import Depends
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from sm_workflows.web.endpoints.actions_api import router as actions
        from sm_workflows.web.endpoints.runs_api import router as runs
        from sm_workflows.web.endpoints.views import approver_router
        from sm_workflows.web.endpoints.views import router as views

        csrf = [Depends(RequiresCsrf())]
        api_router.include_router(runs, dependencies=csrf)
        api_router.include_router(actions, dependencies=csrf)
        view_router.include_router(approver_router)
        view_router.include_router(views)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    def register_schedules(self, registry: ScheduleRegistry) -> None:
        from sm_workflows.engine.schedule import sweep_schedule

        registry.register(sweep_schedule())

    @staticmethod
    def _install_secret(app: FastAPI) -> None:
        """Resume tokens are keyed by the running app's own secret (hosts may
        inject it through ``create_app(settings=...)``); held through a weakref
        because the provider is process-global."""
        from sm_workflows.core import secret

        app_ref = weakref.ref(app)

        def live_secret() -> str:
            live_app = app_ref()
            sm = getattr(getattr(live_app, "state", None), "sm", None)
            return getattr(getattr(sm, "settings", None), "secret_key", "") or ""

        secret.set_secret_provider(live_secret)

    async def on_startup(self, app: FastAPI) -> None:
        from sm_workflows.core import tenancy

        tenancy.configure(app)
        self._install_secret(app)
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)
        from sm_workflows.contracts.registry import discover_definitions

        discover_definitions()
