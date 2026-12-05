"""The one cross-tenant read of the beat sweeps: which tenants have rows to work on.

Delivery, the digest and the prune each list the distinct tenants matching their own
predicates, unscoped, then handle every tenant under its own ``tenant_scope``.
"""

from __future__ import annotations

from typing import Any

from simple_module_db import all_tenants as unscoped
from sqlalchemy import select

from sm_notifications.core import tenancy

__all__ = ["tenants_where"]


async def tenants_where(factory: Any, column: Any, *where: Any) -> list[str]:
    """The sorted distinct values of the tenant ``column`` over rows matching ``where``."""
    with unscoped():
        async with factory() as db:
            stmt = tenancy.all_tenants(select(column).where(*where).distinct())
            return sorted((await db.execute(stmt)).scalars())
