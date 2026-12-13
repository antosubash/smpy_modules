"""Webhooks module constants.

Kept out of call sites so no module name, route, permission, page, queue or
task name appears as a bare literal (enforced by
``scripts/check_hardcoded_strings.py``).
"""

from __future__ import annotations

from typing import Final

DISTRIBUTION: Final = "simple_module_webhooks"
PACKAGE: Final = "sm_webhooks"
MODULE_NAME: Final = "Webhooks"
BASE_NAME: Final = "webhooks"
LOCALE_NAMESPACE: Final = "webhooks"

# Matched against ModuleMeta.name: settings are DB-backed, delivery runs on Celery.
_MODULE_SETTINGS: Final = "Settings"
_MODULE_BACKGROUND_TASKS: Final = "BackgroundTasks"
DEPENDS_ON: Final[tuple[str, ...]] = (
    _MODULE_SETTINGS,
    _MODULE_BACKGROUND_TASKS,
)

ROUTE_PREFIX_API: Final = "/api/webhooks"
ADMIN_VIEW_PREFIX: Final = "/admin/webhooks"
ADMIN_INDEX_PATH: Final = "/"
ADMIN_INDEX_URL: Final = f"{ADMIN_VIEW_PREFIX}/"

MENU_ADMIN_KEY: Final = "webhooks.index"
MENU_ADMIN_LABEL: Final = "Webhooks"
MENU_ADMIN_LABEL_KEY: Final = "webhooks.menu.webhooks"
MENU_ADMIN_GROUP: Final = "system"
MENU_ADMIN_ICON: Final = "send"
MENU_ADMIN_ORDER: Final = 525  # after Notification deliveries (520), before Realtime (530)

PERM_GROUP: Final = "Webhooks"
PERM_GROUP_KEY: Final = "webhooks.permission_group"
PERM_VIEW: Final = "webhooks.view"
PERM_MANAGE: Final = "webhooks.manage"
PERMISSIONS: Final = (PERM_VIEW, PERM_MANAGE)

ROLE_ADMIN: Final = "admin"
DEFAULT_ADMIN_ROLES: Final = (ROLE_ADMIN,)

PAGE_INDEX: Final = "Webhooks/Index"

# Celery: one queue, two tasks (deliver due rows, daily prune).
QUEUE: Final = "webhooks"
TASK_DELIVER: Final = "webhooks.deliver"
TASK_PRUNE: Final = "webhooks.prune"

# Beat: deliver every minute, prune daily at 03:30 UTC.
BEAT_DELIVER: Final = "webhooks-deliver"
BEAT_PRUNE: Final = "webhooks-prune"
DELIVER_INTERVAL_SECONDS: Final = 60.0
DELIVER_EXPIRES_SECONDS: Final = 55
PRUNE_HOUR_UTC: Final = 3
PRUNE_MINUTE_UTC: Final = 30
PRUNE_EXPIRES_SECONDS: Final = 3600

# Tables and indexes.
TABLE_ENDPOINT: Final = "webhooks_endpoint"
TABLE_DELIVERY: Final = "webhooks_delivery"
IX_ENDPOINT_TENANT_ENABLED: Final = "ix_webhooks_endpoint_tenant_enabled"
IX_DELIVERY_STATUS_DUE: Final = "ix_webhooks_delivery_status_due"
IX_DELIVERY_ENDPOINT_CREATED: Final = "ix_webhooks_delivery_endpoint_created"
IX_DELIVERY_TENANT_CREATED: Final = "ix_webhooks_delivery_tenant_created"

# Column lengths.
NAME_LEN: Final = 160
URL_LEN: Final = 2048
SECRET_LEN: Final = 1024
DISABLED_REASON_LEN: Final = 128
USER_ID_LEN: Final = 255
EVENT_NAME_LEN: Final = 128
EVENT_ID_LEN: Final = 64
STATUS_LEN: Final = 16
ERROR_CODE_LEN: Final = 64
RESPONSE_SNIPPET_LEN: Final = 512

# Delivery statuses.
STATUS_PENDING: Final = "pending"
STATUS_DELIVERING: Final = "delivering"
STATUS_DELIVERED: Final = "delivered"
STATUS_FAILED: Final = "failed"
STATUS_DEAD: Final = "dead"
DELIVERY_STATUSES: Final[tuple[str, ...]] = (
    STATUS_PENDING,
    STATUS_DELIVERING,
    STATUS_DELIVERED,
    STATUS_FAILED,
    STATUS_DEAD,
)

# Built-in event names.
EVENT_TEST: Final = "webhooks.test"
EVENT_TEST_LABEL_KEY: Final = "webhooks.events.test_label"
EVENT_TEST_DESC_KEY: Final = "webhooks.events.test_desc"
EVENT_WILDCARD: Final = "*"
EVENT_NAME_SEP: Final = "."

# Secret format & HTTP headers.
SECRET_PREFIX: Final = "whsec_"  # noqa: S105 - public prefix, not a secret
HEADER_SIGNATURE: Final = "X-Webhook-Signature"
HEADER_EVENT: Final = "X-Webhook-Event"
HEADER_EVENT_ID: Final = "X-Webhook-Id"

# Delivery limits, retries & backoff (1m, 5m, 30m, 2h, 8h -> 1 initial + 5 retries = 6 attempts).
BACKOFF_MINUTES: Final[tuple[int, ...]] = (1, 5, 30, 120, 480)
MAX_ATTEMPTS: Final = len(BACKOFF_MINUTES) + 1
CLAIM_LEASE_MINUTES: Final = 5
DELIVERY_BATCH: Final = 100
SEND_TIMEOUT_SECONDS: Final = 10.0
BATCH_SECONDS: Final = CLAIM_LEASE_MINUTES * 60 - SEND_TIMEOUT_SECONDS - 30
MAX_PAYLOAD_BYTES: Final = 65536
RESPONSE_SNIPPET_MAX_BYTES: Final = 512
PRUNE_BATCH: Final = 1000
DEFAULT_DELIVERY_LIMIT: Final = 50
MAX_DELIVERY_LIMIT: Final = 200
MAX_ENDPOINTS_PER_TENANT: Final = 100
MAX_EVENTS_PER_ENDPOINT: Final = 100
LOCK_NAMESPACE_ENDPOINTS: Final = "webhooks:endpoints"

# Setting defaults.
DEFAULT_MAX_CONSECUTIVE_FAILURES: Final = 10
DEFAULT_RETENTION_DAYS: Final = 30
DEFAULT_ROTATION_GRACE_HOURS: Final = 24

# Error codes & messages.
NOT_FOUND_DETAIL: Final = "Not found"
NOT_REDELIVERABLE_DETAIL: Final = "Only failed or dead deliveries can be redelivered"
ERR_ENDPOINT_DISABLED: Final = "endpoint_disabled"
ERR_SECRET_UNREADABLE: Final = "secret_unreadable"  # noqa: S105 - error code constant
ERR_TIMEOUT: Final = "timeout"
ERR_NETWORK: Final = "network_error"
ERR_DNS_TRANSIENT: Final = "dns_transient_error"
ERR_REDIRECT: Final = "redirect_not_allowed"
ERR_INVALID_HEADER: Final = "invalid_header"
ERR_HTTP_STATUS: Final = "http_error"
DISABLED_REASON_FAILURES: Final = "max_consecutive_failures"
DISABLED_REASON_SECRET_UNREADABLE: Final = "secret_unreadable"  # noqa: S105 - reason constant
