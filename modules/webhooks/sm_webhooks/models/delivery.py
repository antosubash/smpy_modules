"""``webhooks_delivery``: durable outbox and delivery audit log for one event and endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import JSON, Column, ForeignKey, Index, Uuid
from sqlmodel import Field

from sm_webhooks.core import constants
from sm_webhooks.models._base import Base
from sm_webhooks.models._cols import dt_col


class WebhookDelivery(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_DELIVERY  # type: ignore[assignment]
    __table_args__ = (
        Index(constants.IX_DELIVERY_STATUS_DUE, "status", "next_attempt_at"),
        Index(constants.IX_DELIVERY_ENDPOINT_CREATED, "tenant_id", "endpoint_id", "created_at"),
        Index(constants.IX_DELIVERY_TENANT_CREATED, "tenant_id", "created_at"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    endpoint_id: uuid.UUID = Field(
        sa_column=Column(
            Uuid(),
            ForeignKey(f"{constants.TABLE_ENDPOINT}.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    event_name: str = Field(max_length=constants.EVENT_NAME_LEN)
    event_id: str = Field(max_length=constants.EVENT_ID_LEN)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )
    status: str = Field(default=constants.STATUS_PENDING, max_length=constants.STATUS_LEN)
    attempts: int = Field(default=0, sa_column_kwargs={"nullable": False})
    next_attempt_at: datetime = dt_col(nullable=False)
    http_status: int | None = Field(default=None)
    error_code: str | None = Field(default=None, max_length=constants.ERROR_CODE_LEN)
    response_snippet: str | None = Field(default=None, max_length=constants.RESPONSE_SNIPPET_LEN)
    delivered_at: datetime | None = dt_col()
    created_at: datetime = dt_col(nullable=False)
