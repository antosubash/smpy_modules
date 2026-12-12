"""The module's registrations: permissions, roles and the sidebar entry."""

from __future__ import annotations

from simple_module_core.access.permissions import PermissionRegistry, grants
from simple_module_core.web.menu import MenuRegistry
from sm_workflows.core import constants as c
from sm_workflows.module import WorkflowsModule


def _role_perms(registry: PermissionRegistry, role: str) -> set[str]:
    return set(registry.get_permissions_for_roles([role], registry.role_map))


def test_module_registers_permissions_and_menu():
    registry = PermissionRegistry()
    WorkflowsModule().register_permissions(registry)
    assert {c.PERM_VIEW, c.PERM_MANAGE, c.PERM_RESUME} <= set(registry.all_permissions)

    admin = _role_perms(registry, c.ROLE_ADMIN)
    assert all(grants(admin, p) for p in (c.PERM_VIEW, c.PERM_MANAGE, c.PERM_RESUME))
    editor = _role_perms(registry, c.ROLE_EDITOR)
    assert grants(editor, c.PERM_VIEW)
    assert not grants(editor, c.PERM_MANAGE)
    assert not grants(editor, c.PERM_RESUME)

    menu = MenuRegistry()
    WorkflowsModule().register_menu_items(menu)
    items = [i for i in menu.all_items if i.url == c.ADMIN_VIEW_URL]
    assert len(items) == 1
    assert items[0].permissions == [c.PERM_VIEW]
    assert items[0].label_key.startswith("workflows.")


def test_constants_match_the_plan():
    assert c.MODULE_NAME == "Workflows"
    assert c.PACKAGE == "sm_workflows"
    assert c.DISTRIBUTION == "simple_module_workflows"
    assert c.QUEUE == "workflows"
    assert (c.TASK_ADVANCE, c.TASK_SWEEP) == ("workflows.advance", "workflows.sweep")
    assert (c.PERM_VIEW, c.PERM_MANAGE, c.PERM_RESUME) == (
        "workflows.view",
        "workflows.manage",
        "workflows.resume",
    )
    assert c.ROUTE_PREFIX_API == "/api/workflows"
    assert c.ADMIN_VIEW_PREFIX == "/admin/workflows"
    assert (c.PAGE_RUNS, c.PAGE_RUN) == ("Workflows/Runs", "Workflows/Run")
    assert c.TOKEN_KEY_INFO == b"simple-module/v1/workflows/resume-token"
    assert c.ENTRY_POINT_GROUP == "simple_module_workflows.definitions"


def test_meta_is_admin_audience():
    assert WorkflowsModule.meta.name == c.MODULE_NAME
    assert WorkflowsModule.meta.i18n_audience == "admin"
    assert c._MODULE_NOTIFICATIONS in WorkflowsModule.meta.optional_depends_on
