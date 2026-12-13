"""``webhooks_endpoint``: tenant-scoped outbound webhook destination."""

from __future__ import annotations

import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import JSON, Column, Index, true
from sqlmodel import Field

from sm_webhooks.core import constants
from sm_webhooks.models._base import Base
from sm_webhooks.models._cols import dt_col


class WebhookEndpoint(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_ENDPOINT  # type: ignore[assignment]
    __table_args__ = (Index(constants.IX_ENDPOINT_TENANT_ENABLED, "tenant_id", "enabled"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=constants.NAME_LEN)
    url: str = Field(max_length=constants.URL_LEN)
    events: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False),
    )
    signing_secret: str = Field(max_length=constants.SECRET_LEN)
    previous_signing_secret: str | None = Field(default=None, max_length=constants.SECRET_LEN)
    previous_secret_expires_at: datetime | None = dt_col()
    enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": true()},
    )
    consecutive_failures: int = Field(default=0, sa_column_kwargs={"nullable": False})
    disabled_reason: str | None = Field(default=None, max_length=constants.DISABLED_REASON_LEN)
    created_by: str | None = Field(default=None, max_length=constants.USER_ID_LEN)
    created_at: datetime = dt_col(nullable=False)
    updated_at: datetime = dt_col(nullable=False)
