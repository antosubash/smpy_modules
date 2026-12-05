"""``workflows_token``: a resume token for one wait of one run.

Only the nonce and the SHA-256 of the raw token are stored: the raw token is
an HMAC over the nonce, so a database leak alone yields no usable token.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from sm_workflows.core import constants
from sm_workflows.models._base import Base
from sm_workflows.models._cols import dt_col, json_col, run_fk


class WorkflowToken(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_TOKEN  # type: ignore[assignment]
    __table_args__ = (
        UniqueConstraint("tenant_id", "token_hash", name=constants.UQ_TOKEN_HASH),
        UniqueConstraint("tenant_id", "run_id", "name", name=constants.UQ_TOKEN_NAME),
    )

    id: int | None = Field(default=None, primary_key=True)
    run_id: str = run_fk()
    name: str = Field(max_length=constants.STEP_NAME_LEN)
    token_hash: str = Field(max_length=constants.HASH_LEN)
    nonce: str = Field(max_length=constants.NONCE_LEN)
    # The bound actor: when set, only this user (or a holder of this role) resumes.
    user_id: str | None = Field(default=None, max_length=constants.USER_ID_LEN)
    role: str | None = Field(default=None, max_length=constants.ROLE_LEN)
    expires_at: datetime = dt_col(nullable=False)
    consumed_at: datetime | None = dt_col()
    payload: Any = json_col()
    created_at: datetime = dt_col(nullable=False)
