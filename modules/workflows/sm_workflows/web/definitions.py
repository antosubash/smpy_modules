"""The ``Workflows/Definitions`` props: each registered definition with the
tenant's run counts, and the names that have runs but no registered definition."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.contracts import list_definitions
from sm_workflows.core.status import RunStatus
from sm_workflows.models import WorkflowRun
from sm_workflows.web import serializers
from sm_workflows.web.queries import stuck_clause, stuck_cutoff

__all__ = ["definitions_props"]

_MESSAGE_LEN = 200


def _message(error: Any) -> str:
    """The first line of a run's error message, cut to ``_MESSAGE_LEN`` (ending in ``…``)."""
    raw = error.get("message") if isinstance(error, dict) else error
    text = "" if raw is None else str(raw)
    lines = text.strip().splitlines()
    first = lines[0] if lines else ""
    return first if len(first) <= _MESSAGE_LEN else first[: _MESSAGE_LEN - 1] + "…"


async def _counts(db: AsyncSession, tenant: str) -> dict[str, dict[str, int]]:
    stmt = (
        select(col(WorkflowRun.name), col(WorkflowRun.status), func.count())
        .where(col(WorkflowRun.tenant_id) == tenant)
        .group_by(col(WorkflowRun.name), col(WorkflowRun.status))
    )
    out: dict[str, dict[str, int]] = {}
    for name, status, n in (await db.execute(stmt)).all():
        out.setdefault(name, {})[status] = int(n)
    return out


async def _stuck(db: AsyncSession, tenant: str) -> dict[str, int]:
    stmt = (
        select(col(WorkflowRun.name), func.count())
        .where(col(WorkflowRun.tenant_id) == tenant, stuck_clause(stuck_cutoff()))
        .group_by(col(WorkflowRun.name))
    )
    return {name: int(n) for name, n in (await db.execute(stmt)).all()}


async def _last_failures(db: AsyncSession, tenant: str) -> dict[str, dict[str, Any]]:
    """The newest ``failed`` run per name (by when it finished, else last update)."""
    when = func.coalesce(col(WorkflowRun.finished_at), col(WorkflowRun.updated_at))
    rank = (
        func.row_number()
        .over(
            partition_by=col(WorkflowRun.name),
            order_by=(when.desc(), col(WorkflowRun.id).desc()),
        )
        .label("rank")
    )
    ranked = (
        select(
            col(WorkflowRun.id).label("id"),
            col(WorkflowRun.name).label("name"),
            when.label("at"),
            col(WorkflowRun.error).label("error"),
            rank,
        )
        .where(
            col(WorkflowRun.tenant_id) == tenant,
            col(WorkflowRun.status) == RunStatus.FAILED.value,
        )
        .subquery()
    )
    stmt = select(ranked.c.id, ranked.c.name, ranked.c.at, ranked.c.error).where(ranked.c.rank == 1)
    return {
        row.name: {
            "run_id": row.id,
            "at": serializers.iso(row.at),
            "message": _message(row.error),
        }
        for row in (await db.execute(stmt)).all()
    }


async def definitions_props(db: AsyncSession, tenant: str) -> dict[str, Any]:
    counts = await _counts(db, tenant)
    stuck = await _stuck(db, tenant)
    failures = await _last_failures(db, tenant)
    registered = {d.name: d for d in list_definitions()}
    definitions = [
        {
            "name": d.name,
            "version": d.version,
            "previous_versions": sorted(d.previous_versions),
            "input_model": d.input_model.__name__,
            "counts": counts.get(d.name, {}),
            "stuck": stuck.get(d.name, 0),
            "last_failure": failures.get(d.name),
        }
        for d in sorted(registered.values(), key=lambda d: d.name)
    ]
    orphans = [
        {"name": name, "counts": counts[name], "stuck": stuck.get(name, 0)}
        for name in sorted(counts)
        if name not in registered
    ]
    return {"definitions": definitions, "orphans": orphans}
