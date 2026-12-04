"""Index status and document count summaries for ``simple_module_search``."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import IndexStatus, SearchSource, SourceFacet
from sm_search.core import constants
from sm_search.core.settings import SearchSettings, current_settings
from sm_search.core.tenancy import tenant_scope
from sm_search.models.document import SearchDocumentRow
from sm_search.models.embedding import SearchEmbeddingRow
from sm_search.models.outbox import SearchOutboxRow


async def get_index_status(
    db: AsyncSession,
    tenant_id: str,
    sources: Iterable[SearchSource],
    *,
    settings: SearchSettings | None = None,
) -> IndexStatus:
    """Return index counts and outbox status for ``tenant_id``."""
    cfg = settings or current_settings()
    source_map = {s.id: s for s in sources}
    with tenant_scope(tenant_id):
        total_docs = int(
            (
                await db.execute(
                    select(func.count(col(SearchDocumentRow.id))).where(
                        col(SearchDocumentRow.tenant_id) == tenant_id
                    )
                )
            ).scalar_one()
        )
        public_docs = int(
            (
                await db.execute(
                    select(func.count(col(SearchDocumentRow.id))).where(
                        col(SearchDocumentRow.tenant_id) == tenant_id,
                        col(SearchDocumentRow.visibility) == constants.VISIBILITY_PUBLIC,
                        col(SearchDocumentRow.is_published).is_(True),
                        col(SearchDocumentRow.index_in_search).is_(True),
                    )
                )
            ).scalar_one()
        )
        embedded_docs = int(
            (
                await db.execute(
                    select(func.count(col(SearchEmbeddingRow.id))).where(
                        col(SearchEmbeddingRow.tenant_id) == tenant_id
                    )
                )
            ).scalar_one()
        )
        pending_outbox = int(
            (
                await db.execute(
                    select(func.count(col(SearchOutboxRow.id))).where(
                        col(SearchOutboxRow.tenant_id) == tenant_id,
                        col(SearchOutboxRow.attempts) < constants.OUTBOX_MAX_ATTEMPTS,
                    )
                )
            ).scalar_one()
        )
        failed_outbox = int(
            (
                await db.execute(
                    select(func.count(col(SearchOutboxRow.id))).where(
                        col(SearchOutboxRow.tenant_id) == tenant_id,
                        col(SearchOutboxRow.attempts) >= constants.OUTBOX_MAX_ATTEMPTS,
                    )
                )
            ).scalar_one()
        )
        per_source_rows = (
            await db.execute(
                select(
                    col(SearchDocumentRow.source_id),
                    func.count(col(SearchDocumentRow.id)),
                )
                .where(col(SearchDocumentRow.tenant_id) == tenant_id)
                .group_by(col(SearchDocumentRow.source_id))
            )
        ).all()

    counts = {str(sid): int(cnt) for sid, cnt in per_source_rows}
    facets: list[SourceFacet] = []
    for sid, src in source_map.items():
        facets.append(
            SourceFacet(
                source_id=sid,
                label=src.label,
                label_key=src.label_key,
                count=counts.pop(sid, 0),
            )
        )
    for sid, cnt in sorted(counts.items()):
        facets.append(SourceFacet(source_id=sid, label=sid, label_key="", count=cnt))

    return IndexStatus(
        total_documents=total_docs,
        public_documents=public_docs,
        embedded_documents=embedded_docs,
        pending_outbox=pending_outbox,
        failed_outbox=failed_outbox,
        indexing_paused=cfg.indexing_paused,
        semantic_enabled=cfg.semantic_enabled,
        sources=tuple(facets),
    )
