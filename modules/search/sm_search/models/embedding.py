"""Optional semantic embedding vector model (``search_embeddings``)."""

from __future__ import annotations

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from sqlalchemy import JSON, Column, ForeignKey, Index, Integer
from sqlmodel import Field

from sm_search.models._base import Base


class SearchEmbeddingRow(Base, AuditMixin, MultiTenantMixin, table=True):  # type: ignore[call-arg]
    """One embedding vector for a public published ``SearchDocumentRow``."""

    __tablename__ = "search_embeddings"
    __table_args__ = (Index("ix_search_embeddings_tenant_dim", "tenant_id", "dim"),)

    id: int | None = Field(default=None, primary_key=True)
    document_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("search_documents.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        )
    )
    dim: int = Field(default=0)
    model_key: str = Field(default="", max_length=120)
    content_hash: str = Field(default="", max_length=64)
    vector_json: list[float] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, default=list),
    )
