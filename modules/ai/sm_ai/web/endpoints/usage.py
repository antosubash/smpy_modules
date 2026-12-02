"""Admin REST endpoint for AI usage summaries. Requires ``ai.manage``."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.permissions import RequiresPermission
from sqlalchemy.ext.asyncio import AsyncSession

from sm_ai.core import constants, tenancy
from sm_ai.usage.queries import UsageSummaryOut, query_usage_summary

router = APIRouter(dependencies=[Depends(tenancy.bind_admin)])

_MANAGE = Depends(RequiresPermission(constants.PERM_MANAGE))


@router.get(constants.ROUTE_USAGE, response_model=UsageSummaryOut, dependencies=[_MANAGE])
async def get_usage_summary(
    days: int = Query(default=30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
) -> UsageSummaryOut:
    """Return aggregated AI usage totals and breakdowns for the trailing ``days`` window."""
    return await query_usage_summary(db, days=days)
