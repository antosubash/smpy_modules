"""Workflows module constants.

Kept out of call sites so no module name, route, permission, page, queue or
task name appears as a bare literal (enforced by
``scripts/check_hardcoded_strings.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

DISTRIBUTION: Final = "simple_module_workflows"
PACKAGE: Final = "sm_workflows"
MODULE_NAME: Final = "Workflows"
BASE_NAME: Final = "workflows"
LOCALE_NAMESPACE: Final = "workflows"

_MODULE_NOTIFICATIONS: Final = "Notifications"
DEPENDS_ON: Final[tuple[str, ...]] = ()
OPTIONAL_DEPENDS_ON: Final[tuple[str, ...]] = (_MODULE_NOTIFICATIONS,)

# Optional notifications integration (registered at import time when installed).
NOTIF_KIND_APPROVAL_REQUESTED: Final = "workflows.approval_requested"
NOTIF_LABEL_KEY_APPROVAL_REQUESTED: Final = "workflows.notifications.approval_requested"
NOTIF_LABEL_APPROVAL_REQUESTED: Final = "Approval requested"
NOTIF_KIND_RUN_FAILED: Final = "workflows.run_failed"
NOTIF_LABEL_KEY_RUN_FAILED: Final = "workflows.notifications.run_failed"
NOTIF_LABEL_RUN_FAILED: Final = "Workflow run failed"

# Celery: one queue, two tasks (an advance per run, the sweep watchdog).
QUEUE: Final = "workflows"
TASK_ADVANCE: Final = "workflows.advance"
TASK_SWEEP: Final = "workflows.sweep"
# A sweep not started within this many seconds is dropped (the next one is due
# soon after): the Celery beat entry's ``expires`` and the in-process job's ``ttl``.
SWEEP_EXPIRES_SECONDS: Final = 25

ROUTE_PREFIX_API: Final = "/api/workflows"
ADMIN_VIEW_PREFIX: Final = "/admin/workflows"
ADMIN_VIEW_URL: Final = ADMIN_VIEW_PREFIX
# The approval page a workflow's email links to (``contracts.approval_path``).
APPROVE_VIEW_PATH: Final = ADMIN_VIEW_PREFIX + "/approve"
INBOX_VIEW_PATH: Final = ADMIN_VIEW_PREFIX + "/inbox"
DEFINITIONS_VIEW_PATH: Final = ADMIN_VIEW_PREFIX + "/definitions"
TOKEN_QUERY: Final = "t"  # noqa: S105 - a query parameter name, not a secret
# A raw resume token is 43 characters; this leaves room and caps what a link can send.
MAX_TOKEN_LEN: Final = 256

MENU_LABEL: Final = "Workflows"
MENU_LABEL_KEY: Final = "workflows.menu.workflows"
MENU_GROUP: Final = "system"
MENU_KEY: Final = "workflows.workflows"
MENU_ICON: Final = "activity"
MENU_ORDER: Final = 500
# "My approvals": no permission, so approvers without ``workflows.view`` still see it.
MENU_INBOX_LABEL: Final = "My approvals"
MENU_INBOX_LABEL_KEY: Final = "workflows.menu.inbox"
MENU_INBOX_KEY: Final = "workflows.inbox"
MENU_INBOX_ORDER: Final = 20

PERM_GROUP: Final = "Workflows"
PERM_GROUP_KEY: Final = "workflows.permission_group"
PERM_VIEW: Final = "workflows.view"
PERM_MANAGE: Final = "workflows.manage"
PERM_RESUME: Final = "workflows.resume"
PERMISSIONS: Final = (PERM_VIEW, PERM_MANAGE, PERM_RESUME)

ROLE_ADMIN: Final = "admin"
ROLE_EDITOR: Final = "editor"
DEFAULT_ADMIN_ROLES: Final = (ROLE_ADMIN,)
DEFAULT_VIEW_ROLES: Final = (ROLE_ADMIN, ROLE_EDITOR)

PAGE_RUNS: Final = "Workflows/Runs"
PAGE_RUN: Final = "Workflows/Run"
PAGE_APPROVE: Final = "Workflows/Approve"
PAGE_INBOX: Final = "Workflows/Inbox"
PAGE_DEFINITIONS: Final = "Workflows/Definitions"

NOT_FOUND_DETAIL: Final = "Not found"
NOT_APPLICABLE_DETAIL: Final = "The run is not in a state this action applies to"

# Admin console.
PAGE_SIZE: Final = 25
# A ``running`` run whose heartbeat is older than this counts as stuck.
STUCK_AFTER_MINUTES: Final = 15
STUCK_FILTER: Final = "stuck"
MAX_NOTE_LEN: Final = 2000
# The host's demo definition; the admin offers "Start demo run" only when it is registered.
DEMO_WORKFLOW: Final = "demo.approval"
# Its human wait: started with a claim of this name so the start can hand out the approval link.
DEMO_APPROVAL_WAIT: Final = "approval"

# HKDF info label for the resume-token MAC key (spec: Security).
TOKEN_KEY_INFO: Final = b"simple-module/v1/workflows/resume-token"

# Modules list their definition modules under this entry-point group.
ENTRY_POINT_GROUP: Final = "simple_module_workflows.definitions"

# Table names (every one ``workflows_<suffix>``).
TABLE_RUN: Final = "workflows_run"
TABLE_STEP: Final = "workflows_step"
TABLE_TOKEN: Final = "workflows_token"  # noqa: S105 - a table name, not a secret

# Constraint and index names, shared by the models and their tests.
IX_RUN_STATUS_WAKE: Final = "ix_workflows_run_status_wake"
UQ_RUN_ACTIVE_START_KEY: Final = "uq_workflows_run_active_start_key"
UQ_STEP_SEQ: Final = "uq_workflows_step_tenant_run_seq"
UQ_STEP_NAME: Final = "uq_workflows_step_tenant_run_name"
UQ_TOKEN_HASH: Final = "uq_workflows_token_tenant_hash"  # noqa: S105 - a constraint name
UQ_TOKEN_NAME: Final = "uq_workflows_token_tenant_run_name"  # noqa: S105 - a constraint name

# Column sizes.
NAME_LEN: Final = 64
STEP_NAME_LEN: Final = 128
STATUS_LEN: Final = 16
KEY_LEN: Final = 255
USER_ID_LEN: Final = 255
ROLE_LEN: Final = 64
HASH_LEN: Final = 64
NONCE_LEN: Final = 64
RUN_ID_LEN: Final = 32
CORRELATION_ID_LEN: Final = 128

# The expiry of the implicit token behind a ``wait_for`` with no timeout. Its
# raw string is never handed out (only ``resume_by_name`` reaches it), so the
# bearer cap ``MAX_TOKEN_TTL`` does not apply: the wait has no deadline and its
# token never expires. 9999-01-01 (not 12-31) keeps any timezone shift in range.
NO_DEADLINE: Final = datetime(9999, 1, 1, tzinfo=UTC)
