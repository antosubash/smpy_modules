"""Durable per-tenant job state for bulk AI alt-text suggestions (#391)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from sqlalchemy import JSON, Column, Index
from sqlmodel import Field

from pagebuilder.models._base import Base


class MediaAltTextJob(Base, AuditMixin, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    """Tracks one bulk AI alt-text suggestion run and its reviewable output.

    Persisting the job row in the database solves three problems at once:
    1. Polling ``GET /uploads/suggest-alt-text/bulk/{job_id}`` works reliably
       immediately after enqueue and regardless of ``background_tasks``
       execution-tracking settings (``off``, ``failures``, ``terminal``).
    2. ``lease_owner``, ``lease_until``, and ``version`` provide atomic
       compare-and-swap (CAS) exclusive execution across both SQLite and
       Postgres so overlapping deliveries never run concurrently or finalize
       another worker's job.
    3. ``claimed_asset_ids`` records each asset via CAS before invoking the
       vision provider, so a redelivered/replayed task never makes duplicate
       provider calls for already-claimed assets.

    ``MediaAsset.alt_text`` is never mutated by the job; suggestions remain
    here until the editor explicitly reviews and saves them.
    """

    __tablename__ = "pagebuilder_media_alt_jobs"
    __table_args__ = (
        Index("ix_pagebuilder_media_alt_jobs_tenant_status", "tenant_id", "status"),
    )

    id: str = Field(primary_key=True, max_length=64)
    status: str = Field(default="queued", max_length=20)
    locale: str = Field(default="en", max_length=12)
    folder: str | None = Field(default=None, max_length=300)
    total: int = Field(default=0)
    processed: int = Field(default=0)
    version: int = Field(default=0)
    lease_owner: str | None = Field(default=None, max_length=64)
    lease_until: datetime | None = Field(default=None)
    suggestions: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    claimed_asset_ids: list[int] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    error: str | None = Field(default=None, max_length=120)
