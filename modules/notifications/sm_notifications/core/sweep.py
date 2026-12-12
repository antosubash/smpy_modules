"""The cross-tenant sweep skeleton shared by delivery, digest and prune.

Each beat sweep lists the distinct tenants matching its predicate unscoped,
filters out invalid tenant ids, resolves the delivery runtime once for the tick,
and runs per-tenant work under ``tenant_scope`` with class-only error logging.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any

from simple_module_db import all_tenants as unscoped
from simple_module_db import no_tenant
from sqlalchemy import select

from sm_notifications.core import tenancy

if TYPE_CHECKING:
    from sm_notifications.delivery.runtime import DeliveryRuntime, RuntimeFor

__all__ = ["resolve_tick_runtime", "sweep_tenants", "tenants_where", "valid_tenants_where"]

logger = logging.getLogger(__name__)


async def tenants_where(factory: Any, column: Any, *where: Any) -> list[str]:
    """The sorted distinct values of the tenant ``column`` over rows matching ``where``."""
    with unscoped():
        async with factory() as db:
            stmt = tenancy.all_tenants(select(column).where(*where).distinct())
            return sorted((await db.execute(stmt)).scalars())


async def valid_tenants_where(
    factory: Any, column: Any, *where: Any, label: str
) -> list[str]:
    """Valid tenant ids matching ``where``; invalid ones are warned and skipped."""
    active: list[str] = []
    for tenant in await tenants_where(factory, column, *where):
        if tenancy.valid_tenant(tenant):
            active.append(tenant)
        else:
            logger.warning("notifications: %s skips rows with invalid tenant %r", label, tenant)
    return active


async def resolve_tick_runtime(factory: Any, runtime_for: RuntimeFor) -> DeliveryRuntime | None:
    """Hydrate and return the delivery runtime once for a tick (``None`` aborts)."""
    async with factory() as db:
        return await runtime_for(db)


async def sweep_tenants(
    factory: Any,
    *,
    column: Any,
    where: Sequence[Any],
    runtime_for: RuntimeFor,
    label: str,
    run_tenant: Callable[[DeliveryRuntime, Any], Awaitable[int]],
) -> int:
    """Run ``run_tenant(runtime, db)`` in every valid tenant matching ``where``."""
    total = 0
    with no_tenant():
        tenants = await valid_tenants_where(factory, column, *where, label=label)
        if not tenants:
            return total
        runtime = await resolve_tick_runtime(factory, runtime_for)
        if runtime is None:
            return total
        for tenant in tenants:
            with tenancy.tenant_scope(tenant):
                async with factory() as db:
                    try:
                        total += await run_tenant(runtime, db)
                    except Exception as exc:  # class only: a message can quote an address
                        logger.warning(
                            "notifications: %s failed for tenant %r (%s)",
                            label,
                            tenant,
                            type(exc).__name__,
                        )
    return total
