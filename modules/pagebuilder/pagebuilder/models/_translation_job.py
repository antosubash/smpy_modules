"""Durable background job state for AI-assisted page draft translation (#393)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from sqlalchemy import JSON, Column, DateTime, Index
from sqlmodel import Field

from pagebuilder.models._base import Base


class PageTranslationJob(Base, AuditMixin, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    """Tracks a chunked AI translation job writing into a sibling page's draft."""

    __tablename__ = "pagebuilder_translation_jobs"

    __table_args__ = (
        Index("ix_pagebuilder_translation_jobs_tenant_page", "tenant_id", "page_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    page_id: int = Field(foreign_key="pagebuilder_pages.id", index=True, ondelete="CASCADE")
    source_page_id: int | None = Field(
        default=None, foreign_key="pagebuilder_pages.id", ondelete="SET NULL"
    )
    source_locale: str | None = Field(default=None, max_length=20)
    target_locale: str = Field(max_length=20)
    billing_subject: str = Field(max_length=128)
    expected_updated_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    status: str = Field(default="pending", max_length=32, index=True)
    version: int = Field(default=0)
    lease_expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    total_chunks: int = Field(default=0)
    completed_chunks: int = Field(default=0)
    chunks_payload: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    translated_chunks: dict[str, list[str]] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    base_snapshot: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    error_code: str | None = Field(default=None, max_length=64)
    error_detail: str | None = Field(default=None, max_length=500)
    model_name: str | None = Field(default=None, max_length=200)
