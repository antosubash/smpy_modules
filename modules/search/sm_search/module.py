"""Search module — unified full-text and optional hybrid semantic search index."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.app_state import get_public_routes, get_rate_limit_rules
from simple_module_core.modules.module import DataCompatibilityIssue, ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection
from simple_module_core.web.rate_limit import RateLimitRegistry, RateLimitRule

from sm_search.core import constants

_VERSION = importlib.metadata.version(constants.DISTRIBUTION)


class SearchModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.ADMIN_VIEW_PREFIX,
        depends_on=list(constants.DEPENDS_ON),
        version=_VERSION,
        i18n_audience="both",
        requires_framework=">=1.0,<2.0",
    )

    def __init__(self) -> None:
        super().__init__()
        self.settings: Any = None

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_search.core.settings import SearchServices, SearchSettings, install

        register_module_settings(
            app,
            constants.PACKAGE,
            SearchSettings,
            lambda defaults: install(SearchServices(settings=self.settings or defaults)),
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
            registry.map_role(role, [constants.PERM_MANAGE])

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.ADMIN_VIEW_URL,
                icon=constants.MENU_ICON,
                group=constants.MENU_GROUP,
                group_key=constants.MENU_GROUP_KEY,
                order=constants.MENU_ORDER,
                section=MenuSection.SIDEBAR,
                permissions=[constants.PERM_VIEW],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from simple_module_hosting.auth.csrf import RequiresCsrf

        from sm_search.web.endpoints.api import router as api
        from sm_search.web.endpoints.views import admin_router

        api_router.include_router(api, dependencies=[Depends(RequiresCsrf())])
        view_router.include_router(admin_router)

    def register_rate_limits(self, registry: RateLimitRegistry) -> None:
        rate = f"{constants.DEFAULT_PUBLIC_RATE_LIMIT_PER_MINUTE}/minute"
        rule = RateLimitRule(rate, key="ip", methods=constants.PUBLIC_METHODS)
        registry.add_exact(constants.PUBLIC_API_PATH, rule)
        registry.add_exact(constants.PUBLIC_SUGGEST_API_PATH, rule)

    async def check_data_compatibility(self, db: Any) -> Sequence[DataCompatibilityIssue]:
        from sm_search.indexing.compatibility import check_search_compatibility

        return await check_search_compatibility(db)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    async def on_startup(self, app: FastAPI) -> None:
        from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider

        from sm_search.contracts.registry import (
            discover_worker_search_sources,
            get_search_source,
            register_search_source,
        )
        from sm_search.core import tenancy
        from sm_search.core.settings import get_app_services
        from sm_search.integrations.chat_provider import register_chat_provider_if_installed
        from sm_search.web.endpoints.views import build_locale_public_router, public_router
        from sm_search.web.shared_props import search_shared_props

        tenancy.configure(app)
        db = getattr(getattr(app.state, "sm", None), "db", None)
        if (session_class := getattr(db, "sync_session_class", None)) is not None:
            tenancy.install_guard(session_class)

        services = get_app_services(app)
        if not services.public_wired:
            prefix = services.settings.public_route_prefix
            app.include_router(public_router, prefix=prefix)
            app.include_router(build_locale_public_router(prefix))
            public_routes = get_public_routes(app)
            if public_routes is not None:
                public_routes.add_exact(constants.PUBLIC_API_PATH, methods=constants.PUBLIC_METHODS)
                public_routes.add_exact(
                    constants.PUBLIC_SUGGEST_API_PATH, methods=constants.PUBLIC_METHODS
                )
                public_routes.add_exact(prefix, methods=constants.PUBLIC_METHODS)
                public_routes.add_prefix(f"{prefix}/", methods=constants.PUBLIC_METHODS)
                public_routes.add_regex(
                    rf"^/[a-z]{{2,3}}(?:-[A-Za-z0-9]{{2,8}})*{re.escape(prefix)}(?:/|$)",
                    methods=constants.PUBLIC_METHODS,
                )
            rate_limits = get_rate_limit_rules(app)
            if rate_limits is not None:
                rate = f"{services.settings.public_rate_limit_per_minute}/minute"
                rule = RateLimitRule(rate, key="ip", methods=constants.PUBLIC_METHODS)
                rate_limits.add_exact(constants.PUBLIC_API_PATH, rule)
                rate_limits.add_exact(constants.PUBLIC_SUGGEST_API_PATH, rule)
            register_inertia_shared_provider(app, search_shared_props)
            services.public_wired = True

        for src in discover_worker_search_sources().values():
            if get_search_source(app, src.id) is None:
                register_search_source(app, src, replace=False)

        register_chat_provider_if_installed(app)
