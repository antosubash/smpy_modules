"""``notifications_notification``: one inbox entry for one user."""

from __future__ import annotations

import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Index, text
from sqlmodel import Field

from sm_notifications.core import constants
from sm_notifications.models._base import Base
from sm_notifications.models._cols import dt_col

_DEDUPE_WHERE = text("dedupe_key IS NOT NULL")


class Notification(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_NOTIFICATION  # type: ignore[assignment]
    __table_args__ = (
        Index(constants.IX_NOTIFICATION_INBOX, "tenant_id", "user_id", "read_at", "created_at"),
        # A repeated notify() with the same key is a no-op. A row without a key
        # never collides, so both dialects get the same partial predicate.
        Index(
            constants.UQ_NOTIFICATION_DEDUPE,
            "tenant_id",
            "user_id",
            "dedupe_key",
            unique=True,
            sqlite_where=_DEDUPE_WHERE,
            postgresql_where=_DEDUPE_WHERE,
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: str = Field(max_length=constants.USER_ID_LEN)
    kind: str = Field(max_length=constants.KIND_LEN)
    title: str = Field(max_length=constants.TITLE_LEN)
    body: str | None = Field(default=None, max_length=constants.BODY_LEN)
    link: str | None = Field(default=None, max_length=constants.LINK_LEN)
    dedupe_key: str | None = Field(default=None, max_length=constants.DEDUPE_KEY_LEN)
    created_at: datetime = dt_col(nullable=False)
    read_at: datetime | None = dt_col()
