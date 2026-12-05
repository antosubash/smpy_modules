"""``workflows_step``: one recorded call (step, sleep, wait or token) of a run.

``seq`` is the call's position in the workflow function; replay matches the
n-th call against the row with ``seq = n``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Column, Text, UniqueConstraint
from sqlmodel import Field

from sm_workflows.core import constants
from sm_workflows.core.status import StepStatus
from sm_workflows.models._base import Base
from sm_workflows.models._cols import counter, dt_col, json_col, run_fk


class WorkflowStep(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_STEP  # type: ignore[assignment]
    __table_args__ = (
        UniqueConstraint("tenant_id", "run_id", "seq", name=constants.UQ_STEP_SEQ),
        UniqueConstraint("tenant_id", "run_id", "name", name=constants.UQ_STEP_NAME),
    )

    id: int | None = Field(default=None, primary_key=True)
    run_id: str = run_fk()
    seq: int
    name: str = Field(max_length=constants.STEP_NAME_LEN)
    kind: str = Field(max_length=constants.STATUS_LEN)
    status: str = Field(default=StepStatus.COMPLETED, max_length=constants.STATUS_LEN)
    output: Any = json_col()
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    attempts: int = counter()
    started_at: datetime = dt_col(nullable=False)
    finished_at: datetime | None = dt_col()
