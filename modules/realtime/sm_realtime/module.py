"""SimpleModule registration for realtime."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
from pathlib import Path

from fastapi import FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_core.settings.module_settings import register_module_settings

from sm_realtime.core import constants
from sm_realtime.core.settings import RealtimeServices, RealtimeSettings, install

_VERSION = importlib.metadata.version("simple_module_realtime")


class RealtimeModule(ModuleBase):
    meta = ModuleMeta(
        name=constants.MODULE_NAME,
        route_prefix=constants.ROUTE_PREFIX_API,
        view_prefix=constants.VIEW_PREFIX,
        optional_depends_on=[constants._MODULE_BACKGROUND_TASKS],
        version=_VERSION,
        i18n_audience="admin",
        requires_framework=">=1.0,<2.0",
    )

    def register_settings(self, app: FastAPI) -> None:
        register_module_settings(
            app,
            constants.PACKAGE,
            RealtimeSettings,
            lambda settings: install(RealtimeServices(settings=settings)),
        )

    def register_permissions(self, registry: PermissionRegistry) -> None:
        registry.add_group(
            constants.PERM_GROUP,
            [constants.PERM_VIEW_DIAGNOSTICS],
            label_key=constants.PERM_GROUP_KEY,
        )
        registry.map_role(constants.ROLE_ADMIN, [constants.PERM_VIEW_DIAGNOSTICS])

    def locale_dirs(self) -> dict[str, Path]:
        base = Path(str(importlib.resources.files(__package__) / "locales"))
        return {constants.LOCALE_NAMESPACE: base}
