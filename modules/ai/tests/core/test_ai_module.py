"""Module registration: meta, settings holder wiring, permissions, menu."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.settings.module_settings import ModuleSettingsRegistry
from simple_module_core.web.menu import MenuRegistry
from sm_ai.core import constants, services
from sm_ai.module import AiModule


def _registry(app):
    """Where the class was registered.

    ``app.state.module_settings_registry`` since framework 0.0.38 (the
    mechanism moved into ``simple_module_core.settings.module_settings``), the
    settings plugin's ``app.state.settings.module_registry`` before it.
    """
    return getattr(app.state, "module_settings_registry", None) or (
        app.state.settings.module_registry
    )


class TestMeta:
    def test_meta(self):
        assert AiModule.meta.name == constants.MODULE_NAME
        assert AiModule.meta.route_prefix == constants.ROUTE_PREFIX_API
        assert AiModule.meta.view_prefix == constants.LEGACY_VIEW_PREFIX
        assert AiModule.meta.admin.prefix == constants.VIEW_PREFIX
        assert constants._MODULE_SETTINGS in AiModule.meta.depends_on

    def test_requires_framework(self):
        assert AiModule.meta.requires_framework is not None


class TestRegisterSettings:
    def test_installs_holder_and_registers_class(self):
        # A minimal stand-in for the settings module's app.state contribution.
        app = FastAPI()
        app.state.settings = SimpleNamespace(module_registry=ModuleSettingsRegistry())
        try:
            AiModule().register_settings(app)
            assert _registry(app).get(constants.PACKAGE) is not None
            state_services = getattr(app.state, constants.PACKAGE)
            # The module-global holder and app.state hold the SAME instance —
            # that identity is what makes hot reload visible to contracts.
            assert services.current_settings() is state_services.settings
        finally:
            services.reset()

    def test_generic_settings_screen_defers_to_the_ai_page(self):
        # #164: /admin/ai/ is the one write path, so its validation (provider list,
        # base URL, embedding_dim bound) and key encryption cannot be bypassed
        # on the generic screen — which then links here and refuses writes.
        app = FastAPI()
        app.state.settings = SimpleNamespace(module_registry=ModuleSettingsRegistry())
        try:
            AiModule().register_settings(app)
            registry = _registry(app)
            assert registry.manage_url(constants.PACKAGE) == constants.MENU_URL
        finally:
            services.reset()

    def test_warns_about_dead_env_vars(self, monkeypatch, caplog):
        # #124: SM_AI_* no longer seeds anything, so a host still setting one
        # is told rather than silently running on the defaults.
        monkeypatch.setenv("SM_AI_CHAT_MODEL", "x")
        app = FastAPI()
        app.state.settings = SimpleNamespace(module_registry=ModuleSettingsRegistry())
        try:
            with caplog.at_level("WARNING", logger="sm_ai.module"):
                AiModule().register_settings(app)
        finally:
            services.reset()
        assert "SM_AI_CHAT_MODEL" in caplog.text


class TestPermissions:
    def test_manage_permission_registered(self):
        registry = PermissionRegistry()
        AiModule().register_permissions(registry)
        assert constants.PERM_MANAGE in registry.all_permissions


class TestMenu:
    def test_menu_entry(self):
        registry = MenuRegistry()
        AiModule().register_menu_items(registry)
        items = [i for i in registry.all_items if i.url == constants.MENU_URL]
        assert len(items) == 1
        assert items[0].group == constants.MENU_GROUP
