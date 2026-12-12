"""Delete a deleted user's or tenant's notifications rows.

* ``UserDeleted``: that user's notifications, deliveries, preferences and email settings in
  **every** tenant: the one cross-tenant write here, whose only predicate is the user. A UUID
  id is matched in both of its stored spellings (hyphenated and bare hex, any case), so a row
  goes with its user whatever spelling a caller handed ``notify()``; any other id is matched
  exactly.
* ``TenantDeleted``: every row of that tenant (an invalid tenant id deletes nothing).

Both events are delivered at least once, so both handlers are idempotent. Correctness never
depends on them: a deleted user or a removed member is skipped at send time anyway. The
handlers run with their own session, and a failure is logged by exception class (a message can
quote an id) and swallowed: a cleanup must never break the event that triggered it.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from typing import Any

from simple_module_db import all_tenants as unscoped
from simple_module_db import finalize_session, mark_written
from sqlalchemy import delete, func

from sm_notifications.core.tenancy import all_tenants, tenant_scope, valid_tenant
from sm_notifications.models import (
    Delivery,
    Notification,
    Preference,
    PushSubscription,
    UserSettings,
)

__all__ = ["delete_tenant_data", "delete_user_data", "on_tenant_deleted", "on_user_deleted"]

logger = logging.getLogger(__name__)

# Children before parents: the deliveries reference the notifications.
_TABLES = tuple(
    m.__table__ for m in (Delivery, Notification, Preference, PushSubscription, UserSettings)
)  # type: ignore[attr-defined]


def _user_match(column: Any, user_id: Any) -> Any:
    try:
        parsed = user_id if isinstance(user_id, uuid.UUID) else uuid.UUID(str(user_id))
    except ValueError:
        return column == str(user_id)
    return func.lower(column).in_((str(parsed), parsed.hex))


async def _run(
    factory: Callable[[], Any], statements: list[Any], scope: AbstractContextManager[Any]
) -> int:
    removed = 0
    with scope:
        async with factory() as session:
            for statement in statements:
                removed += int((await session.execute(statement)).rowcount or 0)
            mark_written(session)  # Core DML: mark it, whatever the session class listens for
            await finalize_session(session)
    return removed


async def delete_user_data(factory: Callable[[], Any], user_id: Any) -> int:
    statements = [all_tenants(delete(t).where(_user_match(t.c.user_id, user_id))) for t in _TABLES]
    return await _run(factory, statements, unscoped())


async def delete_tenant_data(factory: Callable[[], Any], tenant_id: str) -> int:
    if not valid_tenant(tenant_id):
        return 0
    statements = [delete(t).where(t.c.tenant_id == tenant_id) for t in _TABLES]
    return await _run(factory, statements, tenant_scope(tenant_id))


async def on_user_deleted(event: Any, *, factory: Callable[[], Any]) -> int:
    return await delete_user_data(factory, event.user_id)


async def on_tenant_deleted(event: Any, *, factory: Callable[[], Any]) -> int:
    return await delete_tenant_data(factory, event.tenant_id)


def _guarded(
    app: Any, label: str, work: Callable[..., Awaitable[int]]
) -> Callable[[Any], Awaitable[None]]:
    async def handler(event: Any) -> None:
        try:
            removed = await work(event, factory=app.state.sm.db.session_factory)
        except Exception as exc:  # the class only; the message can quote an id
            logger.warning("notifications: cleanup on %s failed (%s)", label, type(exc).__name__)
            return
        if removed:
            logger.info("notifications: removed %d row(s) (%s)", removed, label)

    return handler


def subscribe(bus: Any, app: Any) -> None:
    """Subscribe both handlers; the session factory is read off ``app`` when one runs."""
    from simple_module_core.tenant_events import TenantDeleted
    from simple_module_core.user_events import UserDeleted

    bus.subscribe(UserDeleted, _guarded(app, "user deleted", on_user_deleted))
    bus.subscribe(TenantDeleted, _guarded(app, "tenant deleted", on_tenant_deleted))
