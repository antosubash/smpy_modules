"""``workflows_run``: one execution of a workflow definition."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from simple_module_core.runtime.datetimes import utcnow
from simple_module_db.models.mixins import MultiTenantMixin
from simple_module_db.models.types import AwareDateTime
from sqlalchemy import Index, text
from sqlmodel import Field

from sm_workflows.core import constants
from sm_workflows.core.status import ACTIVE, RunStatus
from sm_workflows.models._base import Base
from sm_workflows.models._cols import counter, dt_col, json_col

_ACTIVE_SQL = ", ".join(f"'{s.value}'" for s in sorted(ACTIVE))
# One active run per (tenant, name, start_key): the idempotent start. A
# finished run frees its key. Both dialects get the same partial predicate.
_ACTIVE_KEY_WHERE = text(f"start_key IS NOT NULL AND status IN ({_ACTIVE_SQL})")


def _new_id() -> str:
    return uuid.uuid4().hex


class WorkflowRun(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_RUN  # type: ignore[assignment]
    __table_args__ = (
        Index(constants.IX_RUN_STATUS_WAKE, "tenant_id", "status", "wake_at"),
        Index(
            constants.UQ_RUN_ACTIVE_START_KEY,
            "tenant_id",
            "name",
            "start_key",
            unique=True,
            sqlite_where=_ACTIVE_KEY_WHERE,
            postgresql_where=_ACTIVE_KEY_WHERE,
        ),
    )

    id: str = Field(default_factory=_new_id, primary_key=True, max_length=constants.RUN_ID_LEN)
    name: str = Field(max_length=constants.NAME_LEN)
    version: int
    status: str = Field(default=RunStatus.PENDING, max_length=constants.STATUS_LEN)
    input: Any = json_col()
    output: Any = json_col()
    # ``{"code": ErrorCode, ...}`` on a failed or cancelled run.
    error: Any = json_col()
    start_key: str | None = Field(default=None, max_length=constants.KEY_LEN)
    initiator_user_id: str | None = Field(default=None, max_length=constants.USER_ID_LEN)
    correlation_id: str | None = Field(default=None, max_length=constants.CORRELATION_ID_LEN)
    wake_at: datetime | None = dt_col()
    # The lease fence of the advance that owns the run; every write checks it.
    fence: int = counter()
    attempts: int = counter()
    heartbeat_at: datetime | None = dt_col()
    created_at: datetime = dt_col(nullable=False)
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=AwareDateTime(),
        sa_column_kwargs={"nullable": False, "onupdate": utcnow},
    )
    finished_at: datetime | None = dt_col()
