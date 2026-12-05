"""Helpers the engine tests share: insert a run, read it back, list its steps."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from sm_workflows.contracts import workflow
from sm_workflows.models import WorkflowRun, WorkflowStep
from sqlalchemy import select, update
from sqlmodel import col


class Empty(BaseModel):
    pass


class Counter:
    """Counts calls per step name: what 'executed once' is measured with."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    def __call__(self, name: str, value: Any = None) -> Any:
        def run() -> Any:
            self.calls[name] = self.calls.get(name, 0) + 1
            return value if value is not None else {"step": name}

        return run


def define(name: str, fn: Any, *, version: int = 1, previous: dict | None = None) -> Any:
    return workflow(name, version=version, previous_versions=previous)(fn)


async def insert_run(sf, name: str, input: Any = None, *, version: int = 1, **fields: Any) -> str:
    """A ``pending`` run, committed, in the bound tenant."""
    async with sf() as db:
        run = WorkflowRun(name=name, version=version, input=input or {}, **fields)
        db.add(run)
        await db.commit()
        return run.id


async def load(sf, run_id: str) -> WorkflowRun:
    async with sf() as db:
        stmt = select(WorkflowRun).where(col(WorkflowRun.id) == run_id)
        return (await db.execute(stmt)).scalar_one()


async def steps(sf, run_id: str) -> list[WorkflowStep]:
    async with sf() as db:
        stmt = (
            select(WorkflowStep)
            .where(col(WorkflowStep.run_id) == run_id)
            .order_by(col(WorkflowStep.seq))
        )
        return list((await db.execute(stmt)).scalars())


async def bump_fence(sf, run_id: str) -> None:
    """What a newer advance does to a stale holder: take the fence away."""
    async with sf() as db:
        await db.execute(
            update(WorkflowRun)
            .where(col(WorkflowRun.id) == run_id)
            .values(fence=col(WorkflowRun.fence) + 100)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
