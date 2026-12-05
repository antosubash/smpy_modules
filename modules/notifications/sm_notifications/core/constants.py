"""Notifications module constants.

Kept out of call sites so no module name, route, permission, page, queue or
task name appears as a bare literal (enforced by
``scripts/check_hardcoded_strings.py``).
"""

from __future__ import annotations

from typing import Final

DISTRIBUTION: Final = "simple_module_notifications"
PACKAGE: Final = "sm_notifications"
MODULE_NAME: Final = "Notifications"
BASE_NAME: Final = "notifications"
LOCALE_NAMESPACE: Final = "notifications"

DEPENDS_ON: Final[tuple[str, ...]] = ()

ROUTE_PREFIX_API: Final = "/api/notifications"
VIEW_PREFIX: Final = "/notifications"
VIEW_URL: Final = VIEW_PREFIX

MENU_LABEL: Final = "Notifications"
MENU_LABEL_KEY: Final = "notifications.menu.notifications"
MENU_ICON: Final = "bell"
MENU_ORDER: Final = 5

PERM_GROUP: Final = "Notifications"
PERM_GROUP_KEY: Final = "notifications.permission_group"
PERM_MANAGE: Final = "notifications.manage"
PERMISSIONS: Final = (PERM_MANAGE,)

ROLE_ADMIN: Final = "admin"
DEFAULT_ADMIN_ROLES: Final = (ROLE_ADMIN,)

# Celery: one queue, three tasks (deliver one, the hourly digest, the daily prune).
QUEUE: Final = "notifications"
TASK_DELIVER: Final = "notifications.deliver"
TASK_DIGEST: Final = "notifications.digest"
TASK_PRUNE: Final = "notifications.prune"

# The realtime channel the inbox listens on.
CHANNEL_NAME: Final = "notifications"

PAGE_INBOX: Final = "Notifications/Inbox"
PAGE_PREFERENCES: Final = "Notifications/Preferences"

NOT_FOUND_DETAIL: Final = "Not found"

# Setting defaults.
DEFAULT_RETENTION_DAYS: Final = 90
DEFAULT_IMMEDIATE_PER_HOUR: Final = 20
DEFAULT_DIGEST_HOUR_UTC: Final = 7
