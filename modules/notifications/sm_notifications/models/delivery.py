"""``notifications_delivery``: the outbox row for one notification and channel."""

from __future__ import annotations

import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Column, ForeignKey, Index, Uuid, false
from sqlmodel import Field

from sm_notifications.core import constants
from sm_notifications.models._base import Base
from sm_notifications.models._cols import dt_col


class Delivery(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_DELIVERY  # type: ignore[assignment]
    __table_args__ = (
        # The idempotency key of the sending: one row per notification and channel.
        Index(
            constants.UQ_DELIVERY_NOTIFICATION_CHANNEL, "notification_id", "channel", unique=True
        ),
        Index(constants.IX_DELIVERY_STATUS_DUE, "status", "next_attempt_at"),
        # The hourly cap query (a user's emails sent since); teardown deletes by user_id across
        # tenants, which this tenant-leading index does not serve.
        Index(constants.IX_DELIVERY_USER_SENT, "tenant_id", "user_id", "status", "sent_at"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    notification_id: uuid.UUID = Field(
        sa_column=Column(
            Uuid(),
            ForeignKey(f"{constants.TABLE_NOTIFICATION}.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    user_id: str = Field(max_length=constants.USER_ID_LEN)
    channel: str = Field(max_length=constants.CHANNEL_LEN)
    status: str = Field(default=constants.STATUS_PENDING, max_length=constants.STATUS_LEN)
    attempts: int = Field(default=0, sa_column_kwargs={"nullable": False})
    next_attempt_at: datetime = dt_col(nullable=False)
    sent_at: datetime | None = dt_col()
    error_code: str | None = Field(default=None, max_length=constants.ERROR_CODE_LEN)
    via_digest: bool = Field(
        default=False, sa_column_kwargs={"nullable": False, "server_default": false()}
    )
    """Sent inside a digest email: the immediate hourly cap counts only the others."""
