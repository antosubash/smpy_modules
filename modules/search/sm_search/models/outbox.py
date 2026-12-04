"""Durable async indexing outbox model (``search_outbox``)."""

from __future__ import annotations

from datetime import UTC, datetime

from simple_module_db.models.mixins import MultiTenantMixin
from sqlalchemy import Column, Index, Text
from sqlmodel import Field

from sm_search.core.constants import OUTBOX_ACTION_UPSERT
from sm_search.models._base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SearchOutboxRow(Base, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    """Pending index mutation queued inside a content write transaction."""

    __tablename__ = "search_outbox"
    __table_args__ = (
        Index("ix_search_outbox_tenant_source_doc", "tenant_id", "source_id", "doc_id"),
        Index("ix_search_outbox_created_at", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    source_id: str = Field(max_length=48)
    doc_id: str = Field(default="", max_length=128)
    action: str = Field(default=OUTBOX_ACTION_UPSERT, max_length=24)
    attempts: int = Field(default=0)
    last_error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=_utcnow)
    locked_at: datetime | None = Field(default=None)
