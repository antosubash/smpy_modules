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

# Tables, indexes and unique keys.
TABLE_NOTIFICATION: Final = "notifications_notification"
TABLE_DELIVERY: Final = "notifications_delivery"
TABLE_PREFERENCE: Final = "notifications_preference"
TABLE_USER_SETTINGS: Final = "notifications_user_settings"
IX_NOTIFICATION_INBOX: Final = "ix_notifications_notification_inbox"
UQ_NOTIFICATION_DEDUPE: Final = "uq_notifications_notification_dedupe"
UQ_DELIVERY_NOTIFICATION_CHANNEL: Final = "uq_notifications_delivery_notification_channel"
IX_DELIVERY_STATUS_DUE: Final = "ix_notifications_delivery_status_due"
UQ_PREFERENCE: Final = "uq_notifications_preference"
UQ_USER_SETTINGS: Final = "uq_notifications_user_settings"

# Column lengths.
USER_ID_LEN: Final = 255
KIND_LEN: Final = 64
TITLE_LEN: Final = 200
BODY_LEN: Final = 2000
LINK_LEN: Final = 2000
DEDUPE_KEY_LEN: Final = 128
CHANNEL_LEN: Final = 16
STATUS_LEN: Final = 16
ERROR_CODE_LEN: Final = 64
EMAIL_MODE_LEN: Final = 16

# Delivery channels and statuses.
CHANNEL_INBOX: Final = "inbox"
CHANNEL_EMAIL: Final = "email"
STATUS_PENDING: Final = "pending"
STATUS_DIGEST: Final = "digest"
STATUS_SENT: Final = "sent"
STATUS_SKIPPED: Final = "skipped"
STATUS_FAILED: Final = "failed"

# Per-user email modes.
EMAIL_MODE_IMMEDIATE: Final = "immediate"
EMAIL_MODE_DAILY: Final = "daily"
EMAIL_MODE_OFF: Final = "off"
EMAIL_MODES: Final = (EMAIL_MODE_IMMEDIATE, EMAIL_MODE_DAILY, EMAIL_MODE_OFF)

# Contract channels (what a kind and a preference name; delivery rows use the two above).
CHANNEL_IN_APP: Final = "in_app"

# notify() limits.
MAX_RECIPIENTS: Final = 500
UNREAD_CAP: Final = 99
FORBIDDEN_LINK_KEYS: Final = frozenset({"token", "t", "code", "otp", "key", "sig", "signature"})
LINK_SCHEMES: Final = ("http", "https")

# Preferences API.
CHANNELS: Final = (CHANNEL_IN_APP, CHANNEL_EMAIL)
KIND_MODULE_SEP: Final = "."
