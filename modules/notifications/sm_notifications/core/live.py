"""Realtime push of the unread count."""

from __future__ import annotations

from collections.abc import Collection
from functools import partial
from typing import Any

from fastapi import Request
from simple_module_core.access.resources import ResourcePrincipal
from sm_realtime.contracts import broadcast_sync

from sm_notifications.core import constants
from sm_notifications.core.tenancy import bound_tenant


async def own_key(request: Request, principal: ResourcePrincipal, key: str | None) -> bool:
    """A user may listen only on their own id (an IDOR guard)."""
    return principal.user_id is not None and key == str(principal.user_id)


def after_commit(db: Any, user_ids: Collection[str]) -> None:
    """Tell each user's open pages to reload ``notifications``, once ``db`` commits.

    Nothing on a rollback. ``broadcast_sync`` reaches the web process's hub when
    there is one and Redis from a worker, so one path serves both.
    """
    from background_tasks.executions.after_commit import after_commit as run_after_commit

    users = list(dict.fromkeys(user_ids))
    if not users:
        return
    tenant = bound_tenant()
    run_after_commit(
        db,
        [
            partial(
                broadcast_sync,
                constants.CHANNEL_NAME,
                key=user,
                only=constants.LIVE_ONLY,
                to_others=False,
                tenant_id=tenant,
            )
            for user in users
        ],
    )
