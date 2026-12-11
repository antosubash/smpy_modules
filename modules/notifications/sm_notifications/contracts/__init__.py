"""Public contract of notifications: ``notify()``, ``notify_in_worker()``, kinds, ``check_link``."""

from __future__ import annotations

from sm_notifications.contracts.kinds import all_kinds, get_kind, register_kind
from sm_notifications.contracts.notify import notify, notify_in_worker
from sm_notifications.contracts.types import Channel, NotificationKind
from sm_notifications.core.links import check_link
from sm_notifications.core.tenancy import TenantUnbound
from sm_notifications.inbox.queries import unread as unread_count

__all__ = [
    "Channel",
    "NotificationKind",
    "TenantUnbound",
    "all_kinds",
    "check_link",
    "get_kind",
    "notify",
    "notify_in_worker",
    "register_kind",
    "unread_count",
]
