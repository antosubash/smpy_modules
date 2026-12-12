"""``notifications_push_subscription``: one browser/device Web Push subscription per user."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Index
from sqlmodel import Field

from sm_notifications.core import constants
from sm_notifications.models._base import Base
from sm_notifications.models._cols import dt_col


def endpoint_hash(endpoint: str) -> str:
    """Stable SHA-256 hex digest of a push endpoint URL (fits every B-tree index limit)."""
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


class PushSubscription(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_PUSH_SUBSCRIPTION  # type: ignore[assignment]
    __table_args__ = (
        Index(
            constants.UQ_PUSH_SUBSCRIPTION_ENDPOINT,
            "tenant_id",
            "user_id",
            "endpoint_hash",
            unique=True,
        ),
        Index(constants.IX_PUSH_SUBSCRIPTION_USER, "tenant_id", "user_id"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: str = Field(max_length=constants.USER_ID_LEN)
    endpoint: str = Field(max_length=constants.PUSH_ENDPOINT_LEN)
    endpoint_hash: str = Field(max_length=constants.PUSH_ENDPOINT_HASH_LEN)
    p256dh: str = Field(max_length=constants.PUSH_KEY_LEN)
    auth: str = Field(max_length=constants.PUSH_KEY_LEN)
    user_agent: str | None = Field(default=None, max_length=constants.PUSH_UA_LEN)
    created_at: datetime = dt_col(nullable=False)
    last_used_at: datetime | None = dt_col()
