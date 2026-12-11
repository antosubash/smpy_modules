"""The admin console's Inertia pages: runs, run, definitions, approval page and inbox."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_workflows.core import constants
from sm_workflows.web import queries
from sm_workflows.web.approve import approve_props
from sm_workflows.web.definitions import definitions_props
from sm_workflows.web.endpoints.deps import (
    Principal,
    RunId,
    Tenant,
    require_signed_in,
    require_view,
)
from sm_workflows.web.inbox import inbox_props

# Pages for any signed-in user; included before ``router`` so its ``/{run_id}``
# catch-all never shadows them.
approver_router = APIRouter(dependencies=[require_signed_in])
router = APIRouter(dependencies=[require_view])

# ``?page=`` is parsed leniently (``queries.page_number``): a bad value is page 1; only one
# longer than ``PAGE_PARAM_LEN`` is a 422.
PAGE_PARAM_LEN = 12

# The link carries a bearer token: keep it out of caches and off other origins. Same-origin
# Referer stays, so the top bar's language switch can redirect back to this page.
_PRIVATE_HEADERS = {"Referrer-Policy": "same-origin", "Cache-Control": "no-store"}


@approver_router.get("/approve", response_model=None)
async def approve_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    # Reject a repeated ?t= parameter rather than silently taking the last value.
    values = request.query_params.getlist(constants.TOKEN_QUERY)
    raw = values[0] if len(values) == 1 else None
    props = await approve_props(db, tenant, raw, principal, request)
    response = await inertia.render(constants.PAGE_APPROVE, props)
    response.headers.update(_PRIVATE_HEADERS)
    return response


@approver_router.get("/inbox", response_model=None)
async def inbox_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    page: str | None = Query(default=None, max_length=PAGE_PARAM_LEN),
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    props = await inbox_props(db, tenant, principal, queries.page_number(page), request)
    return await inertia.render(constants.PAGE_INBOX, props)


@router.get("/", response_model=None)
async def runs_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    status: str | None = Query(default=None, max_length=constants.STATUS_LEN),
    name: str | None = Query(default=None, max_length=constants.NAME_LEN),
    page: str | None = Query(default=None, max_length=PAGE_PARAM_LEN),
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    props = await queries.runs_props(
        db,
        tenant,
        principal,
        status=status,
        name=name,
        page=queries.page_number(page),
        request=request,
    )
    return await inertia.render(constants.PAGE_RUNS, props)


@router.get("/definitions", response_model=None)
async def definitions_page(
    inertia: InertiaDep, tenant: Tenant, db: AsyncSession = Depends(get_db)
) -> InertiaResponse:
    return await inertia.render(constants.PAGE_DEFINITIONS, await definitions_props(db, tenant))


@router.get("/{run_id}", response_model=None)
async def run_page(
    request: Request,
    inertia: InertiaDep,
    tenant: Tenant,
    principal: Principal,
    run_id: str = RunId,
    db: AsyncSession = Depends(get_db),
) -> InertiaResponse:
    props = await queries.run_props(db, tenant, run_id, principal, request)
    if props is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    return await inertia.render(constants.PAGE_RUN, props)
