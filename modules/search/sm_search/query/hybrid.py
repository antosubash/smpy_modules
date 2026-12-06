"""Optional hybrid semantic ranking via Reciprocal Rank Fusion (RRF)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.contracts.types import SearchResponse
from sm_search.core.constants import HYBRID_CANDIDATE_K, RRF_K
from sm_search.indexing.embeddings import embed_query_vector
from sm_search.models.document import SearchDocumentRow
from sm_search.models.embedding import SearchEmbeddingRow
from sm_search.query.predicates import row_to_hit

_MAX_JSON_SCAN = 2_000


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def reciprocal_rank_fusion(
    keyword_ids: list[int],
    semantic_ids: list[int],
    *,
    k: int = RRF_K,
) -> list[tuple[int, float]]:
    """Merge keyword and semantic rank lists using ``1/(k + rank)``."""
    scores: dict[int, float] = {}
    for rank, doc_id in enumerate(keyword_ids, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    for rank, doc_id in enumerate(semantic_ids, start=1):
        scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


async def semantic_rank_authorized(
    db: AsyncSession,
    tenant_id: str,
    query: str,
    authorized_doc_ids: list[int],
    *,
    limit: int = HYBRID_CANDIDATE_K,
) -> list[int] | None:
    """Rank ``authorized_doc_ids`` by cosine similarity to ``query``.

    Returns ``None`` when the embedder is unconfigured or fails so callers
    can gracefully fall back to keyword-only results.
    """
    if not authorized_doc_ids or not query:
        return None
    embedded = await embed_query_vector(query)
    if embedded is None:
        return None
    query_vec, query_dim = embedded

    rows = (
        await db.execute(
            select(
                col(SearchEmbeddingRow.document_id),
                col(SearchEmbeddingRow.vector_json),
            )
            .where(
                col(SearchEmbeddingRow.tenant_id) == tenant_id,
                col(SearchEmbeddingRow.dim) == query_dim,
                col(SearchEmbeddingRow.document_id).in_(authorized_doc_ids[:_MAX_JSON_SCAN]),
            )
            .limit(_MAX_JSON_SCAN)
        )
    ).all()
    if not rows:
        return []

    scored = [
        (int(doc_id), cosine_similarity(query_vec, vec))
        for doc_id, vec in rows
        if isinstance(vec, list) and len(vec) == query_dim
    ]
    scored.sort(key=lambda item: item[1], reverse=True)
    return [doc_id for doc_id, score in scored[:limit] if score > 0.0]


async def try_hybrid_page(
    db: AsyncSession,
    tenant_id: str,
    query: str,
    authorized_predicate: Any,
    full_predicate: Any,
    score_expr: Any,
    total_kw: int,
    clamped_limit: int,
    clamped_offset: int,
    facets: tuple[Any, ...],
) -> SearchResponse | None:
    """Attempt hybrid RRF ranking over authorized documents; return ``None`` to fall back."""
    kw_top = (
        await db.execute(
            select(col(SearchDocumentRow.id))
            .where(full_predicate)
            .order_by(score_expr.desc(), col(SearchDocumentRow.id).desc())
            .limit(HYBRID_CANDIDATE_K)
        )
    ).scalars().all()
    auth_ids = [
        int(i)
        for i in (
            await db.execute(
                select(col(SearchDocumentRow.id)).where(authorized_predicate).limit(_MAX_JSON_SCAN)
            )
        ).scalars()
        if i is not None
    ]
    sem_ids = await semantic_rank_authorized(
        db, tenant_id, query, auth_ids, limit=HYBRID_CANDIDATE_K
    )
    if not sem_ids:
        return None
    kw_ids = [int(i) for i in kw_top if i is not None]
    fused = reciprocal_rank_fusion(kw_ids, sem_ids)
    if not fused:
        return None

    fused_ids = {doc_id for doc_id, _ in fused}
    kw_in_fused = int(
        (
            await db.execute(
                select(func.count(col(SearchDocumentRow.id))).where(
                    full_predicate,
                    col(SearchDocumentRow.id).in_(fused_ids),
                )
            )
        ).scalar_one()
    )
    remaining_kw = max(0, total_kw - kw_in_fused)
    total_union = len(fused_ids) + remaining_kw

    page_slice = fused[clamped_offset : clamped_offset + clamped_limit]
    page_ids = [doc_id for doc_id, _ in page_slice]
    score_map = dict(page_slice)

    if len(page_ids) < clamped_limit and remaining_kw > 0:
        tail_offset = max(0, clamped_offset - len(fused))
        tail_limit = clamped_limit - len(page_ids)
        tail_rows = (
            await db.execute(
                select(col(SearchDocumentRow.id), score_expr.label("_score"))
                .where(full_predicate, col(SearchDocumentRow.id).notin_(fused_ids))
                .order_by(score_expr.desc(), col(SearchDocumentRow.id).desc())
                .offset(tail_offset)
                .limit(tail_limit)
            )
        ).all()
        for doc_id, raw_score in tail_rows:
            if doc_id is not None:
                int_id = int(doc_id)
                page_ids.append(int_id)
                score_map[int_id] = float(raw_score or 0.0)

    if not page_ids:
        rows_by_id: dict[int | None, SearchDocumentRow] = {}
    else:
        rows_by_id = {
            row.id: row
            for row in (
                await db.execute(
                    select(SearchDocumentRow).where(
                        authorized_predicate,
                        col(SearchDocumentRow.tenant_id) == tenant_id,
                        col(SearchDocumentRow.id).in_(page_ids),
                    )
                )
            ).scalars()
        }
    hits = tuple(
        row_to_hit(rows_by_id[doc_id], query, score_map[doc_id])
        for doc_id in page_ids
        if doc_id in rows_by_id
    )
    return SearchResponse(
        query=query,
        total=total_union,
        limit=clamped_limit,
        offset=clamped_offset,
        mode="hybrid",
        hits=hits,
        facets=facets,
    )
