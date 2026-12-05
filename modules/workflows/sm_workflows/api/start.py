"""``start_workflow``: insert a ``pending`` run and enqueue its first advance."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel
from simple_module_core.runtime.context import sm_context
from simple_module_core.runtime.correlation import validated_correlation_id
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.contracts.registry import get_definition
from sm_workflows.contracts.serialization import dump_json
from sm_workflows.contracts.types import DEFAULT_TOKEN_TTL, Started, WorkflowError
from sm_workflows.core.status import ACTIVE_VALUES
from sm_workflows.core.tenancy import bound_tenant
from sm_workflows.engine import tokens
from sm_workflows.engine.dispatch import schedule_advance
from sm_workflows.models import WorkflowRun

__all__ = ["start_workflow"]


async def _active_with_key(db: AsyncSession, name: str, key: str) -> str | None:
    stmt = select(col(WorkflowRun.id)).where(
        col(WorkflowRun.name) == name,
        col(WorkflowRun.start_key) == key,
        col(WorkflowRun.status).in_(ACTIVE_VALUES),
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def start_workflow(
    db: AsyncSession,
    name: str,
    input: BaseModel | dict[str, Any],
    *,
    key: str | None = None,
    claims: Iterable[str] = (),
    initiator_user_id: str | None = None,
) -> Started:
    """Insert a ``pending`` run of ``name`` in the caller's transaction.

    ``key`` makes the start idempotent: while a run with that key is active,
    starting again returns it (``created=False``, no tokens). ``claims``
    pre-create resume tokens (default TTL, no actor binding) so a payload
    that arrives before the run reaches ``wait_for`` is buffered; their raw
    strings are returned in ``Started.tokens``.
    """
    definition = get_definition(name)
    if definition is None:
        raise WorkflowError(f"no workflow named {name!r}")
    raw_input = input.model_dump(mode="json") if isinstance(input, BaseModel) else input
    data = definition.input_model.model_validate(raw_input)
    tenant = bound_tenant()
    if key is not None and (existing := await _active_with_key(db, name, key)):
        return Started(run_id=existing, created=False)
    run = WorkflowRun(
        name=name,
        version=definition.version,
        input=dump_json(data),
        start_key=key,
        initiator_user_id=initiator_user_id or sm_context.user_id,
        correlation_id=validated_correlation_id(sm_context.correlation_id),
        tenant_id=tenant,
    )
    try:
        async with db.begin_nested():
            db.add(run)
            await db.flush()
    except IntegrityError:
        # A concurrent start with the same key won the partial unique index.
        if key is not None and (existing := await _active_with_key(db, name, key)):
            return Started(run_id=existing, created=False)
        raise
    raws: dict[str, str] = {}
    expires_at = utcnow() + DEFAULT_TOKEN_TTL
    for claim in dict.fromkeys(claims):
        raws[claim] = await tokens.create_token(db, run.id, claim, expires_at=expires_at)
    schedule_advance(db, run.id, tenant)
    return Started(run_id=run.id, created=True, tokens=raws)
