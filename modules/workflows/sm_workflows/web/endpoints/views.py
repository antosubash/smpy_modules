"""The admin console's Inertia pages: the runs list and one run."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_workflows.core import constants
from sm_workflows.web import queries
from sm_workflows.web.endpoints.deps import Principal, Tenant, require_view

router = APIRouter(dependencies=[require_view])


@router.get("/", response_model=None)
async def runs_page(
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    status: str | None = Query(default=None, max_length=constants.STATUS_LEN),
    name: str | None = Query(default=None, max_length=constants.NAME_LEN),
    page: int = Query(default=1, ge=1),
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    props = await queries.runs_props(db, tenant, principal, status=status, name=name, page=page)
    return await inertia.render(constants.PAGE_RUNS, props)


@router.get("/{run_id}", response_model=None)
async def run_page(
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    run_id: str = Path(max_length=constants.RUN_ID_LEN),
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    props = await queries.run_props(db, tenant, run_id, principal)
    if props is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    return await inertia.render(constants.PAGE_RUN, props)
