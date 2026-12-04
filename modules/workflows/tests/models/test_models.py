"""The workflows tables: keys, uniqueness, tenancy and the fail-closed guard."""

from __future__ import annotations

from datetime import timedelta

import pytest
from simple_module_core.diagnostics._tenancy import check_tenant_unique_keys, module_tables
from simple_module_core.runtime.datetimes import utcnow
from sm_workflows.core import constants as c
from sm_workflows.core.status import ACTIVE, ErrorCode, RunStatus, StepKind, StepStatus
from sm_workflows.core.tenancy import TenantUnbound, tenant_scope
from sm_workflows.models import WorkflowRun, WorkflowStep, WorkflowToken
from sm_workflows.module import WorkflowsModule
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError


def _run(**kw) -> WorkflowRun:
    return WorkflowRun(name=kw.pop("name", "demo.approval"), version=1, input={"a": 1}, **kw)


async def test_insert_run_step_and_token(db):
    run = _run(initiator_user_id="u1", correlation_id="corr")
    db.add(run)
    await db.flush()
    assert len(run.id) == 32
    assert run.status == RunStatus.PENDING
    assert (run.fence, run.attempts) == (0, 0)
    assert run.tenant_id == "default"

    db.add(
        WorkflowStep(
            run_id=run.id,
            seq=0,
            name="prepare",
            kind=StepKind.STEP,
            status=StepStatus.COMPLETED,
            output={"prepared": True},
        )
    )
    db.add(
        WorkflowToken(
            run_id=run.id,
            name="approval",
            token_hash="h" * 64,
            nonce="n" * 43,
            role="admin",
            expires_at=utcnow() + timedelta(days=3),
        )
    )
    await db.commit()

    step = (await db.execute(select(WorkflowStep))).scalar_one()
    assert step.output == {"prepared": True}
    token = (await db.execute(select(WorkflowToken))).scalar_one()
    assert token.consumed_at is None
    assert token.expires_at.tzinfo is not None
    loaded = (await db.execute(select(WorkflowRun))).scalar_one()
    assert loaded.input == {"a": 1}
    assert loaded.created_at.tzinfo is not None


async def test_duplicate_step_seq_raises(db):
    run = _run()
    db.add(run)
    await db.flush()
    for name in ("a", "b"):
        db.add(
            WorkflowStep(
                run_id=run.id, seq=0, name=name, kind=StepKind.STEP, status=StepStatus.COMPLETED
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_duplicate_step_name_raises(db):
    run = _run()
    db.add(run)
    await db.flush()
    for seq in (0, 1):
        db.add(
            WorkflowStep(
                run_id=run.id, seq=seq, name="a", kind=StepKind.STEP, status=StepStatus.COMPLETED
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_duplicate_token_hash_raises(db):
    run = _run()
    db.add(run)
    await db.flush()
    for name in ("a", "b"):
        db.add(
            WorkflowToken(
                run_id=run.id,
                name=name,
                token_hash="h" * 64,
                nonce=name,
                expires_at=utcnow(),
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_duplicate_active_start_key_raises(db):
    db.add(_run(start_key="k1"))
    await db.flush()
    db.add(_run(start_key="k1", status=RunStatus.WAITING))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_start_key_reusable_once_first_is_completed(db):
    first = _run(start_key="k1")
    db.add(first)
    await db.flush()
    first.status = RunStatus.COMPLETED
    await db.flush()
    db.add(_run(start_key="k1"))
    await db.flush()
    db.add(_run(start_key="k1", name="other.flow"))
    await db.flush()


async def test_null_start_keys_never_collide(db):
    db.add(_run())
    db.add(_run())
    await db.flush()


@pytest.mark.unbound_tenant
async def test_same_start_key_in_another_tenant_allowed(db_state):
    for tenant in ("t1", "t2"):
        with tenant_scope(tenant):
            async with db_state.session_factory() as session:
                session.add(_run(start_key="k1"))
                await session.commit()
    with tenant_scope("t2"):
        async with db_state.session_factory() as session:
            rows = (await session.execute(select(WorkflowRun))).scalars().all()
    assert [r.tenant_id for r in rows] == ["t2"]


@pytest.mark.unbound_tenant
async def test_unbound_select_and_flush_raise(db_state):
    async with db_state.session_factory() as session:
        with pytest.raises(TenantUnbound):
            await session.execute(select(WorkflowRun))
    async with db_state.session_factory() as session:
        session.add(_run())
        with pytest.raises(TenantUnbound):
            await session.flush()


def test_tables_and_constraint_names():
    tables = {t.name for t in module_tables(WorkflowsModule())}
    assert tables == {c.TABLE_RUN, c.TABLE_STEP, c.TABLE_TOKEN}
    run_indexes = {i.name: i for i in WorkflowRun.__table__.indexes}  # type: ignore[attr-defined]
    assert [col.name for col in run_indexes[c.IX_RUN_STATUS_WAKE].columns] == [
        "tenant_id",
        "status",
        "wake_at",
    ]
    partial = run_indexes[c.UQ_RUN_ACTIVE_START_KEY]
    assert partial.unique
    assert partial.dialect_options["sqlite"]["where"] is not None
    assert partial.dialect_options["postgresql"]["where"] is not None


def test_sm024_reports_nothing():
    tables = module_tables(WorkflowsModule())
    assert len(tables) == 3
    assert check_tenant_unique_keys(tables, c.MODULE_NAME) == []


def test_status_enums():
    assert {RunStatus.PENDING, RunStatus.RUNNING, RunStatus.SLEEPING, RunStatus.WAITING} == ACTIVE
    assert {s.value for s in RunStatus} == {
        "pending",
        "running",
        "sleeping",
        "waiting",
        "completed",
        "failed",
        "cancelled",
    }
    assert {k.value for k in StepKind} == {"step", "sleep", "wait", "token"}
    assert {s.value for s in StepStatus} == {"completed", "failed", "waiting"}
    assert {e.value for e in ErrorCode} == {
        "step_failed",
        "replay_mismatch",
        "version_mismatch",
        "stuck",
        "definition_missing",
        "cancelled",
    }
