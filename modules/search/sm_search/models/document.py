"""Indexed search document model (``search_documents``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from simple_module_db.models.types import TSVector
from sqlalchemy import JSON, Column, Index, Text, UniqueConstraint
from sqlmodel import Field

from sm_search.core.constants import VISIBILITY_PRIVATE
from sm_search.models._base import Base

SEARCH_DOC_UNIQUE_CONSTRAINT = "uq_search_documents_tenant_source_doc_locale"


class SearchDocumentRow(Base, AuditMixin, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    """One indexed document (per tenant, source, doc_id, and locale)."""

    __tablename__ = "search_documents"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "source_id",
            "doc_id",
            "locale",
            name=SEARCH_DOC_UNIQUE_CONSTRAINT,
        ),
        Index(
            "ix_search_documents_public_lookup",
            "tenant_id",
            "visibility",
            "is_published",
            "locale",
        ),
        Index("ix_search_documents_tenant_source", "tenant_id", "source_id"),
        Index(
            "ix_search_documents_search_vector_gin",
            "search_vector",
            postgresql_using="gin",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    source_id: str = Field(max_length=48)
    doc_id: str = Field(max_length=128)
    locale: str = Field(default="", max_length=12)
    title: str = Field(default="", max_length=500)
    summary: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    body: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    url: str = Field(default="", max_length=500)
    admin_url: str = Field(default="", max_length=500)
    visibility: str = Field(default=VISIBILITY_PRIVATE, max_length=16)
    is_published: bool = Field(default=False)
    index_in_search: bool = Field(default=True)
    owner_id: str | None = Field(default=None, max_length=64)
    required_permission: str | None = Field(default=None, max_length=120)
    allowed_roles: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
    facets: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, default=dict),
    )
    sort_date: datetime | None = Field(default=None)
    embeddable: bool = Field(default=True)
    content_hash: str = Field(default="", max_length=64)
    search_vector: str | None = Field(
        default=None,
        sa_column=Column(TSVector, nullable=True),
    )
