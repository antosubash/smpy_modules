"""Chat module — generic cross-module workspace assistant built on ``simple_module_ai``."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
from pathlib import Path

from fastapi import APIRouter, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.web.menu import MenuItem, MenuRegistry, MenuSection

from sm_chat.core import constants

_VERSION = importlib.metadata.version("simple_module_chat")


class ChatModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.VIEW_PREFIX,
        depends_on=[constants._MODULE_AI, constants._MODULE_SETTINGS],
        version=_VERSION,
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        from simple_module_core.settings.module_settings import register_module_settings

        from sm_chat.core.settings import ChatServices, ChatSettings, install

        register_module_settings(
            app,
            constants.PACKAGE,
            ChatSettings,
            lambda s: install(ChatServices(settings=s)),
        )

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            list(constants.PERMISSIONS),
            label_key=constants.PERM_GROUP_KEY,
        )
        for role in constants.DEFAULT_ROLES:
            registry.map_role(role, list(constants.PERMISSIONS))

    def register_menu_items(self, registry: MenuRegistry) -> None:
        registry.add(
            MenuItem(
                key=constants.MENU_KEY,
                label=constants.MENU_LABEL,
                label_key=constants.MENU_LABEL_KEY,
                url=constants.MENU_URL,
                icon=constants.MENU_ICON,
                order=constants.MENU_ORDER,
                section=MenuSection.SIDEBAR,
                permissions=[constants.PERM_USE],
            )
        )

    def register_routes(self, api_router: APIRouter, view_router: APIRouter) -> None:
        from sm_chat.web.endpoints.api import router as api
        from sm_chat.web.endpoints.views import router as views

        api_router.include_router(api)
        view_router.include_router(views)

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}

    async def on_startup(self, app: FastAPI) -> None:
        from simple_module_hosting.frontend.shared_props import register_inertia_shared_provider
        from sm_ai.contracts import register_agent

        from sm_chat.agent.definition import build_chat_agent_definition
        from sm_chat.core import tenancy
        from sm_chat.web.shared_props import chat_shared_props

        tenancy.configure(app)
        register_agent(app, build_chat_agent_definition(app), overwrite=True)
        register_inertia_shared_provider(app, chat_shared_props)
