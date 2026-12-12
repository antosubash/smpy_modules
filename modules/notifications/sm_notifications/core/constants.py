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

# Matched against ModuleMeta.name: settings are DB-backed, delivery runs on Celery.
_MODULE_SETTINGS: Final = "Settings"
_MODULE_BACKGROUND_TASKS: Final = "BackgroundTasks"
_MODULE_REALTIME: Final = "realtime"
DEPENDS_ON: Final[tuple[str, ...]] = (
    _MODULE_SETTINGS,
    _MODULE_BACKGROUND_TASKS,
    _MODULE_REALTIME,
)

ROUTE_PREFIX_API: Final = "/api/notifications"
VIEW_PREFIX: Final = "/notifications"
VIEW_URL: Final = VIEW_PREFIX
PUSH_SW_PATH: Final = "/sw.js"
PUSH_SW_URL: Final = f"{VIEW_PREFIX}{PUSH_SW_PATH}"
ADMIN_VIEW_PREFIX: Final = "/admin/notifications"
ADMIN_DELIVERIES_PATH: Final = "/deliveries"
ADMIN_DELIVERIES_URL: Final = f"{ADMIN_VIEW_PREFIX}{ADMIN_DELIVERIES_PATH}"
ADMIN_API_DELIVERIES_PREFIX: Final = "/admin/deliveries"

MENU_KEY: Final = "notifications.inbox"
MENU_LABEL: Final = "Notifications"
MENU_LABEL_KEY: Final = "notifications.menu.notifications"
MENU_ICON: Final = "bell"
MENU_ORDER: Final = 12  # after the framework Dashboard (10), before the Assistant (15)

MENU_ADMIN_KEY: Final = "notifications.deliveries"
MENU_ADMIN_LABEL: Final = "Notification deliveries"
MENU_ADMIN_LABEL_KEY: Final = "notifications.menu.deliveries"
MENU_ADMIN_GROUP: Final = "system"
MENU_ADMIN_ICON: Final = "bell"
MENU_ADMIN_ORDER: Final = 520  # after Workflows (500), before Realtime (530)

PERM_GROUP: Final = "Notifications"
PERM_GROUP_KEY: Final = "notifications.permission_group"
PERM_VIEW: Final = "notifications.view"
PERM_MANAGE: Final = "notifications.manage"
PERMISSIONS: Final = (PERM_VIEW, PERM_MANAGE)

ROLE_ADMIN: Final = "admin"
DEFAULT_ADMIN_ROLES: Final = (ROLE_ADMIN,)

# Celery: one queue, three tasks (deliver one, the hourly digest, the daily prune).
QUEUE: Final = "notifications"
TASK_DELIVER: Final = "notifications.deliver"
TASK_DIGEST: Final = "notifications.digest"
TASK_PRUNE: Final = "notifications.prune"

# Beat: deliver every minute, digest at the top of every hour, prune daily at 03:00 UTC.
BEAT_DELIVER: Final = "notifications-deliver"
BEAT_DIGEST: Final = "notifications-digest"
BEAT_PRUNE: Final = "notifications-prune"
DELIVER_INTERVAL_SECONDS: Final = 60.0
DELIVER_EXPIRES_SECONDS: Final = 55
DIGEST_EXPIRES_SECONDS: Final = 3500
PRUNE_HOUR_UTC: Final = 3
PRUNE_EXPIRES_SECONDS: Final = 3600

# The realtime channel the inbox listens on.
CHANNEL_NAME: Final = "notifications"

# The realtime event the inbox page reloads its props on.
LIVE_ONLY: Final = ("notifications",)
SHARED_PROP: Final = "notifications"

PAGE_SIZE: Final = 25
CURSOR_SEP: Final = "|"

PAGE_INBOX: Final = "Notifications/Inbox"
PAGE_PREFERENCES: Final = "Notifications/Preferences"
PAGE_DELIVERIES: Final = "Notifications/Deliveries"

NOT_FOUND_DETAIL: Final = "Not found"
NOT_FAILED_DETAIL: Final = "Only failed deliveries can be retried"
DASHBOARD_FAILURE_LIMIT: Final = 50
ERR_UNKNOWN: Final = "unknown"

# Setting defaults.
DEFAULT_RETENTION_DAYS: Final = 90
DEFAULT_IMMEDIATE_PER_HOUR: Final = 20
DEFAULT_DIGEST_HOUR_UTC: Final = 7

# Tables, indexes and unique keys.
TABLE_NOTIFICATION: Final = "notifications_notification"
TABLE_DELIVERY: Final = "notifications_delivery"
TABLE_PREFERENCE: Final = "notifications_preference"
TABLE_USER_SETTINGS: Final = "notifications_user_settings"
TABLE_PUSH_SUBSCRIPTION: Final = "notifications_push_subscription"
IX_NOTIFICATION_INBOX: Final = "ix_notifications_notification_inbox"
UQ_NOTIFICATION_DEDUPE: Final = "uq_notifications_notification_dedupe"
UQ_DELIVERY_NOTIFICATION_CHANNEL: Final = "uq_notifications_delivery_notification_channel"
IX_DELIVERY_STATUS_DUE: Final = "ix_notifications_delivery_status_due"
IX_DELIVERY_USER_SENT: Final = "ix_notifications_delivery_user_sent"
UQ_PREFERENCE: Final = "uq_notifications_preference"
UQ_USER_SETTINGS: Final = "uq_notifications_user_settings"
UQ_PUSH_SUBSCRIPTION_ENDPOINT: Final = "uq_notifications_push_subscription_endpoint"
IX_PUSH_SUBSCRIPTION_USER: Final = "ix_notifications_push_subscription_user"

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
PUSH_ENDPOINT_LEN: Final = 2048
PUSH_ENDPOINT_HASH_LEN: Final = 64
PUSH_KEY_LEN: Final = 256
PUSH_UA_LEN: Final = 512

# Delivery channels and statuses.
CHANNEL_EMAIL: Final = "email"
CHANNEL_PUSH: Final = "push"
DELIVERY_CHANNELS: Final[tuple[str, ...]] = (CHANNEL_EMAIL, CHANNEL_PUSH)
STATUS_PENDING: Final = "pending"
STATUS_DIGEST: Final = "digest"
STATUS_SENT: Final = "sent"
STATUS_SKIPPED: Final = "skipped"
STATUS_FAILED: Final = "failed"
DELIVERY_STATUSES: Final[tuple[str, ...]] = (
    STATUS_PENDING,
    STATUS_DIGEST,
    STATUS_SENT,
    STATUS_FAILED,
    STATUS_SKIPPED,
)

# Per-user email modes.
EMAIL_MODE_IMMEDIATE: Final = "immediate"
EMAIL_MODE_DAILY: Final = "daily"
EMAIL_MODE_OFF: Final = "off"

# Contract channels (what a kind and a preference name; delivery rows use the two above).
CHANNEL_IN_APP: Final = "in_app"

# notify() limits.
MAX_RECIPIENTS: Final = 500
UNREAD_CAP: Final = 99
FORBIDDEN_LINK_KEYS: Final = frozenset({"token", "t", "code", "otp", "key", "sig", "signature"})
LINK_SCHEMES: Final = ("http", "https")

# Preferences API.
CHANNELS: Final = (CHANNEL_IN_APP, CHANNEL_EMAIL, CHANNEL_PUSH)
KIND_MODULE_SEP: Final = "."

# Web Push limits and defaults.
MAX_PUSH_SUBSCRIPTIONS_PER_USER: Final = 20
PUSH_TTL_SECONDS: Final = 86400
PUSH_VAPID_EXP_SECONDS: Final = 12 * 3600
PUSH_PAYLOAD_MAX_BYTES: Final = 3072
PUSH_RECORD_SIZE: Final = 4096
PUSH_API_PREFIX: Final = "/push"

# Email delivery.
DELIVERY_BATCH: Final = 200
MAX_ATTEMPTS: Final = 5
BACKOFF_MINUTES: Final = (1, 5, 15, 60)
"""The wait after failed attempt 1, 2, 3 and 4; the fifth failure is final."""
CLAIM_LEASE_MINUTES: Final = 10
"""How long a claimed row is left alone: a worker killed mid-send is retried after it."""
SEND_TIMEOUT_SECONDS: Final = 30.0
BATCH_SECONDS: Final = CLAIM_LEASE_MINUTES * 60 - SEND_TIMEOUT_SECONDS - 60
"""No send starts later than this into a batch, so the last one ends inside the lease."""
RATE_WINDOW_MINUTES: Final = 60
WORKER_APP_TTL_SECONDS: Final = 600.0
PREFERENCES_URL: Final = f"{VIEW_PREFIX}/preferences"
UNSUBSCRIBE_PATH_SUFFIX: Final = "/unsubscribe/{token}"
UNSUBSCRIBE_PREFIX: Final = f"{VIEW_PREFIX}/unsubscribe/"
UNSUBSCRIBE_SCOPE_ALL: Final = "*"
UNSUBSCRIBE_TOKEN_TTL_SECONDS: Final = 14 * 24 * 3600
"""How long a one-click email unsubscribe token stays valid (14 days)."""
UNSUBSCRIBE_HEADER_POST_VALUE: Final = "List-Unsubscribe=One-Click"
MAX_UNSUBSCRIBE_URL_LEN: Final = 978
"""Max URL length so ``List-Unsubscribe: <url>`` stays within SMTP's 998-byte line limit."""

# Delivery error codes (``notifications_delivery.error_code``).
ERR_NO_USER: Final = "no_user"
ERR_NO_NOTIFICATION: Final = "no_notification"
ERR_INACTIVE: Final = "inactive"
ERR_UNVERIFIED: Final = "unverified"
ERR_NO_EMAIL: Final = "no_email"
ERR_NOT_MEMBER: Final = "not_member"
ERR_NO_TRANSPORT: Final = "no_transport"
ERR_SEND_FAILED: Final = "send_failed"
ERR_SEND_TIMEOUT: Final = "send_timeout"
ERR_RENDER_FAILED: Final = "render_failed"
ERR_LEASE_EXPIRED: Final = "lease_expired"
ERR_EMAIL_OFF: Final = "email_off"
ERR_EMAIL_DISABLED: Final = "email_disabled"
"""The ``email_enabled`` setting (the admin kill switch) was off when the row came up."""
ERR_PUSH_DISABLED: Final = "push_disabled"
"""The ``push_enabled`` setting (the admin kill switch) was off when the row came up."""
ERR_PUSH_NOT_CONFIGURED: Final = "push_not_configured"
"""VAPID keys or subject were missing or unreadable when the row came up."""
ERR_PUSH_OFF: Final = "push_off"
"""The recipient turned push or in-app off for this kind before delivery."""
ERR_NO_SUBSCRIPTIONS: Final = "no_subscriptions"
"""The recipient has no active push subscriptions."""
ERR_CAP_EXCEEDED: Final = "cap_exceeded"
"""The recipient already reached ``immediate_per_hour`` push deliveries in the last hour."""
ERR_PUSH_REJECTED: Final = "push_rejected"
"""The push service rejected the request with a non-transient status."""

# The daily digest and the prune.
DIGEST_MAX_ITEMS: Final = 50
DIGEST_AGE_HOURS: Final = 24
"""Rows older than this go out at the next hourly run, the digest hour or not."""
PRUNE_BATCH: Final = 1000
