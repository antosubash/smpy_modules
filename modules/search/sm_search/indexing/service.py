"""Indexing service: upsert, delete, reindex, and flush."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import delete, func, literal_column, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import SearchDocument, SearchSource
from sm_search.core import constants
from sm_search.core.tenancy import tenant_scope
from sm_search.indexing.embeddings import (
    compute_content_hash,
    delete_embeddings_for_doc_ids,
    resolve_ai_embedder,
    sync_embedding_for_row,
)
from sm_search.models.document import SearchDocumentRow


def _is_postgres(db: AsyncSession) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


async def _update_pg_search_vector(db: AsyncSession, row: SearchDocumentRow) -> None:
    """Populate weighted PostgreSQL ``tsvector`` (title=A, summary=B, body=C)."""
    if not _is_postgres(db) or row.id is None:
        return
    vec_expr = (
        func.setweight(
            func.to_tsvector("simple", func.coalesce(row.title, "")), literal_column("'A'")
        )
        .op("||")(
            func.setweight(
                func.to_tsvector("simple", func.coalesce(row.summary, "")), literal_column("'B'")
            )
        )
        .op("||")(
            func.setweight(
                func.to_tsvector("simple", func.coalesce(row.body, "")), literal_column("'C'")
            )
        )
    )
    await db.execute(
        update(SearchDocumentRow)
        .where(
            col(SearchDocumentRow.tenant_id) == row.tenant_id,
            col(SearchDocumentRow.id) == row.id,
        )
        .values(search_vector=vec_expr)
    )


def _apply_doc_fields(row: SearchDocumentRow, doc: SearchDocument, content_hash: str) -> None:
    row.title = doc.title[:500]
    row.summary = doc.summary
    row.body = doc.body
    row.url = doc.url[:500]
    row.admin_url = doc.admin_url[:500]
    row.visibility = doc.visibility
    row.is_published = doc.is_published
    row.index_in_search = doc.index_in_search
    row.owner_id = doc.owner_id
    row.required_permission = doc.required_permission
    row.allowed_roles = list(doc.allowed_roles)
    row.facets = dict(doc.facets)
    row.sort_date = doc.sort_date
    row.embeddable = doc.embeddable
    row.content_hash = content_hash


async def upsert_documents(
    db: AsyncSession,
    tenant_id: str,
    documents: Iterable[SearchDocument],
    *,
    with_embeddings: bool = False,
) -> int:
    """Upsert normalized :class:`SearchDocument` rows for ``tenant_id``."""
    resolved = resolve_ai_embedder() if with_embeddings else None
    count = 0
    with tenant_scope(tenant_id):
        for doc in documents:
            if doc.tenant_id != tenant_id:
                raise ValueError(
                    f"Document tenant {doc.tenant_id!r} does not match bound tenant {tenant_id!r}."
                )
            content_hash = compute_content_hash(doc.title, doc.summary, doc.body)
            existing = (
                await db.execute(
                    select(SearchDocumentRow).where(
                        col(SearchDocumentRow.tenant_id) == tenant_id,
                        col(SearchDocumentRow.source_id) == doc.source_id,
                        col(SearchDocumentRow.doc_id) == doc.doc_id,
                        col(SearchDocumentRow.locale) == doc.locale,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                row = SearchDocumentRow(
                    tenant_id=tenant_id,
                    source_id=doc.source_id,
                    doc_id=doc.doc_id,
                    locale=doc.locale,
                )
            else:
                row = existing
            _apply_doc_fields(row, doc, content_hash)
            db.add(row)
            await db.flush()
            await _update_pg_search_vector(db, row)
            needs_sync = (
                with_embeddings
                or not doc.is_published
                or doc.visibility != constants.VISIBILITY_PUBLIC
            )
            if needs_sync:
                await sync_embedding_for_row(db, row, resolved=resolved)
            count += 1
    return count


async def delete_document(
    db: AsyncSession,
    tenant_id: str,
    source_id: str,
    doc_id: str,
) -> int:
    """Delete all locale rows (and embeddings) for ``(tenant_id, source_id, doc_id)``."""
    with tenant_scope(tenant_id):
        ids = list(
            (
                await db.execute(
                    select(col(SearchDocumentRow.id)).where(
                        col(SearchDocumentRow.tenant_id) == tenant_id,
                        col(SearchDocumentRow.source_id) == source_id,
                        col(SearchDocumentRow.doc_id) == doc_id,
                    )
                )
            ).scalars()
        )
        valid_ids = [i for i in ids if i is not None]
        if not valid_ids:
            return 0
        await delete_embeddings_for_doc_ids(db, tenant_id, valid_ids)
        await db.execute(
            delete(SearchDocumentRow).where(
                col(SearchDocumentRow.tenant_id) == tenant_id,
                col(SearchDocumentRow.id).in_(valid_ids),
            )
        )
        return len(valid_ids)


async def flush_index(
    db: AsyncSession,
    tenant_id: str,
    *,
    source_id: str | None = None,
) -> int:
    """Remove all indexed documents (and embeddings) for ``tenant_id``."""
    with tenant_scope(tenant_id):
        stmt = select(col(SearchDocumentRow.id)).where(
            col(SearchDocumentRow.tenant_id) == tenant_id
        )
        if source_id is not None:
            stmt = stmt.where(col(SearchDocumentRow.source_id) == source_id)
        ids = [i for i in (await db.execute(stmt)).scalars() if i is not None]
        if not ids:
            return 0
        await delete_embeddings_for_doc_ids(db, tenant_id, ids)
        await db.execute(
            delete(SearchDocumentRow).where(
                col(SearchDocumentRow.tenant_id) == tenant_id,
                col(SearchDocumentRow.id).in_(ids),
            )
        )
        return len(ids)


async def reindex_source(
    db: AsyncSession,
    tenant_id: str,
    source: SearchSource,
    *,
    with_embeddings: bool = False,
) -> int:
    """Full reindex of ``source`` for ``tenant_id``, pruning stale documents."""
    seen_keys: set[tuple[str, str]] = set()
    docs: list[SearchDocument] = []
    with tenant_scope(tenant_id):
        async for doc in source.iter_documents(db, tenant_id):
            seen_keys.add((doc.doc_id, doc.locale))
            docs.append(doc)
    indexed = await upsert_documents(db, tenant_id, docs, with_embeddings=with_embeddings)
    with tenant_scope(tenant_id):
        existing = (
            await db.execute(
                select(
                    col(SearchDocumentRow.id),
                    col(SearchDocumentRow.doc_id),
                    col(SearchDocumentRow.locale),
                ).where(
                    col(SearchDocumentRow.tenant_id) == tenant_id,
                    col(SearchDocumentRow.source_id) == source.id,
                )
            )
        ).all()
        stale_ids = [
            int(row_id)
            for row_id, doc_id, locale in existing
            if row_id is not None and (doc_id, locale) not in seen_keys
        ]
        if stale_ids:
            await delete_embeddings_for_doc_ids(db, tenant_id, stale_ids)
            await db.execute(
                delete(SearchDocumentRow).where(
                    col(SearchDocumentRow.tenant_id) == tenant_id,
                    col(SearchDocumentRow.id).in_(stale_ids),
                )
            )
    return indexed


from sm_search.indexing.outbox_drain import drain_outbox, drain_outbox_if_eager  # noqa: E402
from sm_search.indexing.status import get_index_status  # noqa: E402

__all__ = [
    "delete_document",
    "drain_outbox",
    "drain_outbox_if_eager",
    "flush_index",
    "get_index_status",
    "reindex_source",
    "upsert_documents",
]
