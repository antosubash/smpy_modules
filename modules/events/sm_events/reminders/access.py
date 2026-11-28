"""Run the send-time access check when a follow is read or written.

The response carries ``deliverable`` and ``reminders_no_access`` for an actual loss of access;
the stored follow can resume after access is restored. Tenant roles resolve through the same
framework principal as the worker.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from simple_module_core.access.resources import ResourcePrincipal

from sm_events.core.tenancy import bound_tenant
from sm_events.reminders.recipients import eligible
from sm_events.reminders.runtime import web_runtime

__all__ = ["deliverable"]


async def deliverable(
    app: Any, db: Any, who: ResourcePrincipal, event_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of ``event_ids``, the events a reminder could still be sent to ``who`` for, right now."""
    if who.user_id is None or not event_ids:
        return set()
    found = await eligible(
        db, web_runtime(app), tenant_id=bound_tenant(), wanted={who.user_id: set(event_ids)}
    )
    got = found.allowed.get(who.user_id)
    return got[1] if got is not None else set()
