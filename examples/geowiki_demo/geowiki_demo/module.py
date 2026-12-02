"""GeoWiki Demo SimpleModule entry point."""

from __future__ import annotations

import importlib.resources
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from geowiki_demo import constants

_VERSION = "0.0.17"


class GeoWikiDemoModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.VIEW_PREFIX,
        depends_on=[constants.DEP_AI],
        version=_VERSION,
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    async def on_startup(self, app: FastAPI) -> None:
        """Register the GeoWiki domain assistant on ``app.state.sm_ai``."""
        from geowiki_demo.agents.assistant import register_geowiki_agents
        from geowiki_demo.domain.store import get_store

        # Initialize app-scoped demo parcel store so test apps stay isolated.
        get_store(app)
        register_geowiki_agents(app)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.MODULE_NAME,
            [constants.PERM_LABEL, constants.PERM_REVIEW],
        )

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.MENU_URL,
                icon=constants.MENU_ICON,
                order=constants.MENU_ORDER,
                section=MenuSection.SIDEBAR,
                group=constants.MENU_GROUP,
                group_key=constants.MENU_GROUP_KEY,
                permissions=[constants.PERM_LABEL],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from geowiki_demo.web.api import router as api
        from geowiki_demo.web.views import router as views

        api_router.include_router(api, dependencies=[Depends(RequiresCsrf())])
        view_router.include_router(views)
