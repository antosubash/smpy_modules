"""Module registration, metadata, permissions, menu, and Celery task discovery tests."""

from __future__ import annotations

from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.web.menu import MenuRegistry
from sm_webhooks import task_config, tasks
from sm_webhooks.core import constants
from sm_webhooks.module import WebhooksModule


def test_module_meta_and_locales():
    mod = WebhooksModule()
    assert mod.meta.name == "Webhooks"
    assert mod.meta.i18n_audience == "admin"
    assert mod.meta.route_prefix == "/api/webhooks"
    assert mod.meta.admin_view_prefix == "/admin/webhooks"
    dirs = mod.locale_dirs()
    assert "webhooks" in dirs
    assert (dirs["webhooks"] / "en.json").is_file()
    assert (dirs["webhooks"] / "de.json").is_file()


def test_permissions_and_menu():
    mod = WebhooksModule()
    perms = PermissionRegistry()
    mod.register_permissions(perms)
    assert set(constants.PERMISSIONS) <= set(perms.get_permissions_for_roles(["admin"]))

    menu = MenuRegistry()
    mod.register_menu_items(menu)
    assert len(menu.all_items) == 1
    item = menu.all_items[0]
    assert item.url == "/admin/webhooks/"
    assert item.group == "system"
    assert item.permissions == [constants.PERM_VIEW]


def test_task_config_and_tasks():
    assert constants.QUEUE in task_config.QUEUES
    assert constants.TASK_DELIVER in task_config.TASK_ROUTES
    assert constants.TASK_PRUNE in task_config.TASK_ROUTES
    assert constants.BEAT_DELIVER in task_config.BEAT_SCHEDULE
    assert constants.BEAT_PRUNE in tasks.BEAT_SCHEDULE
    assert tasks.deliver_task.name == constants.TASK_DELIVER
    assert tasks.prune_task.name == constants.TASK_PRUNE
