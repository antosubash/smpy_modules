"""JSON reads behind the admin pages: the same shapes as their props."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_workflows.core import constants
from sm_workflows.web import queries
from sm_workflows.web.endpoints.deps import Principal, Tenant, require_view

router = APIRouter(prefix="/runs", dependencies=[require_view])


@router.get("")
async def list_runs(
    tenant: Tenant,
    principal: Principal,
    status: str | None = Query(default=None, max_length=constants.STATUS_LEN),
    name: str | None = Query(default=None, max_length=constants.NAME_LEN),
    page: int = Query(default=1, ge=1),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await queries.runs_props(db, tenant, principal, status=status, name=name, page=page)


@router.get("/{run_id}")
async def get_run(
    tenant: Tenant,
    principal: Principal,
    run_id: str = Path(max_length=constants.RUN_ID_LEN),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    props = await queries.run_props(db, tenant, run_id, principal)
    if props is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    return props
