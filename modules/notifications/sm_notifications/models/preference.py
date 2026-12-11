"""``notifications_preference`` and ``notifications_user_settings``."""

from __future__ import annotations

import uuid
from datetime import datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Index
from sqlmodel import Field

from sm_notifications.core import constants
from sm_notifications.models._base import Base
from sm_notifications.models._cols import dt_col


class Preference(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    """A user's choice for one kind and channel. A missing row means the kind's default."""

    __tablename__ = constants.TABLE_PREFERENCE  # type: ignore[assignment]
    __table_args__ = (
        Index(constants.UQ_PREFERENCE, "tenant_id", "user_id", "kind", "channel", unique=True),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: str = Field(max_length=constants.USER_ID_LEN)
    kind: str = Field(max_length=constants.KIND_LEN)
    channel: str = Field(max_length=constants.CHANNEL_LEN)
    enabled: bool = Field(default=True, sa_column_kwargs={"nullable": False})


class UserSettings(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    __tablename__ = constants.TABLE_USER_SETTINGS  # type: ignore[assignment]
    __table_args__ = (Index(constants.UQ_USER_SETTINGS, "tenant_id", "user_id", unique=True),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: str = Field(max_length=constants.USER_ID_LEN)
    email_mode: str = Field(
        default=constants.EMAIL_MODE_IMMEDIATE, max_length=constants.EMAIL_MODE_LEN
    )
    last_digest_at: datetime | None = dt_col()
