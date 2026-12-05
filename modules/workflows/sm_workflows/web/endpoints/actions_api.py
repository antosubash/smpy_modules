"""The admin console's writes: cancel, retry, replay, resume a wait, start the demo.

CSRF is enforced on the router by ``module.register_routes``. Each action
re-checks its permission here; resume also checks the wait's actor binding
(inside ``resume_by_name``) and answers every refusal as ``not_found``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StrictBool
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_workflows import api
from sm_workflows.contracts import (
    Delivered,
    Pending,
    ResumeResult,
    approval_path,
    get_definition,
)
from sm_workflows.core import constants
from sm_workflows.web import queries
from sm_workflows.web.approve import is_not_ready
from sm_workflows.web.endpoints.deps import (
    CurrentActor,
    Principal,
    RunId,
    Tenant,
    require_manage,
    require_resume,
    require_signed_in,
)
from sm_workflows.web.inbox import is_answerable

router = APIRouter()

WaitName = Path(max_length=constants.STEP_NAME_LEN)


class ReplayBody(BaseModel):
    seq: int = Field(ge=0)


class ResumeBody(BaseModel):
    approved: StrictBool
    note: str = Field(default="", max_length=constants.MAX_NOTE_LEN)


class ApproveBody(BaseModel):
    token: str = Field(min_length=1, max_length=constants.MAX_TOKEN_LEN)
    approved: StrictBool
    note: str = Field(default="", max_length=constants.MAX_NOTE_LEN)


async def _control(
    db: AsyncSession, tenant: str, run_id: str, action: Callable[[], Awaitable[bool]]
) -> dict[str, Any]:
    if await queries.load_run(db, tenant, run_id) is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    if not await action():
        await db.rollback()
        raise HTTPException(status_code=409, detail=constants.NOT_APPLICABLE_DETAIL)
    await db.commit()
    run = await queries.load_run(db, tenant, run_id)
    return {"ok": True, "status": run.status if run is not None else None}


@router.post("/runs/{run_id}/cancel", dependencies=[require_manage])
async def cancel_run(
    tenant: Tenant, run_id: str = RunId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await _control(db, tenant, run_id, lambda: api.cancel(db, run_id))


@router.post("/runs/{run_id}/retry", dependencies=[require_manage])
async def retry_run(
    tenant: Tenant, run_id: str = RunId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await _control(db, tenant, run_id, lambda: api.retry(db, run_id))


@router.post("/runs/{run_id}/replay", dependencies=[require_manage])
async def replay_run(
    body: ReplayBody, tenant: Tenant, run_id: str = RunId, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await _control(db, tenant, run_id, lambda: api.replay_from(db, run_id, body.seq))


def _result(result: ResumeResult) -> Literal["delivered", "pending", "not_found", "not_ready"]:
    if isinstance(result, Delivered):
        return "delivered"
    if isinstance(result, Pending):
        return "pending"
    return "not_found"


@router.post("/runs/{run_id}/waits/{name}/resume", dependencies=[require_resume])
async def resume_wait(
    body: ResumeBody,
    _tenant: Tenant,
    actor: CurrentActor,
    run_id: str = RunId,
    name: str = WaitName,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    payload = {"approved": body.approved, "note": body.note}
    result = await api.resume_by_name(db, run_id, name, payload, principal=actor)
    await db.commit()
    return {"result": _result(result)}


@router.post("/approve", dependencies=[require_signed_in])
async def approve(
    body: ApproveBody, tenant: Tenant, actor: CurrentActor, db: AsyncSession = Depends(get_db)
) -> dict[str, str]:
    """Answer a wait through its emailed token; the actor binding decides, not a permission."""
    # Answer only a wait the run is parked on: an early answer would consume the
    # token before ``run.token`` binds it, and the run would then fail.
    if await is_not_ready(db, tenant, body.token, actor):
        return {"result": "not_ready"}
    payload = {"approved": body.approved, "note": body.note}
    result = await api.resume(db, body.token, payload, principal=actor)
    await db.commit()
    return {"result": _result(result)}


@router.post("/inbox/{run_id}/{name}/resume", dependencies=[require_signed_in])
async def inbox_resume(
    body: ResumeBody,
    tenant: Tenant,
    actor: CurrentActor,
    principal: Principal,
    run_id: str = RunId,
    name: str = WaitName,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Answer a wait from the inbox: the actor binding decides, and a wait bound to
    nobody also needs ``workflows.resume`` (``resume_by_name`` alone would open it to anyone)."""
    if not await is_answerable(db, tenant, run_id, name):
        # A claim the run has not reached (or no open wait at all): spend nothing.
        return {"result": "not_found"}
    payload = {"approved": body.approved, "note": body.note}
    result = await api.resume_by_name(
        db,
        run_id,
        name,
        payload,
        principal=actor,
        allow_unbound=principal.has(constants.PERM_RESUME),
    )
    await db.commit()
    return {"result": _result(result)}


@router.post("/demo/start", dependencies=[require_manage])
async def start_demo(
    _tenant: Tenant, actor: CurrentActor, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    if get_definition(constants.DEMO_WORKFLOW) is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    # The early claim takes the ``admin`` binding when the run's ``token`` step runs.
    started = await api.start_workflow(
        db,
        constants.DEMO_WORKFLOW,
        {},
        claims=[constants.DEMO_APPROVAL_WAIT],
        initiator_user_id=actor.id,
    )
    await db.commit()
    return {
        "run_id": started.run_id,
        "created": started.created,
        "approval_path": approval_path(started.tokens[constants.DEMO_APPROVAL_WAIT]),
    }
