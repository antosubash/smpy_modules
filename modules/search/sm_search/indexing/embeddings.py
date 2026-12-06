"""Optional embedding generation via ``simple_module_ai`` contracts.

Embeddings are strictly public-content-only: only documents with
``visibility == "public"``, ``is_published == True``, ``index_in_search == True``,
and ``embeddable == True`` are ever sent to ``resolve_embedder()``.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.core.constants import VISIBILITY_PUBLIC
from sm_search.models.document import SearchDocumentRow
from sm_search.models.embedding import SearchEmbeddingRow

logger = logging.getLogger(__name__)
_WS_RE = re.compile(r"\s+")
_MAX_EMBED_CHARS = 8_000


def compute_content_hash(title: str, summary: str, body: str) -> str:
    """Stable SHA-256 hash of normalized searchable text."""
    normalized = _WS_RE.sub(" ", f"{title}\n{summary}\n{body}").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def is_embeddable_row(row: SearchDocumentRow) -> bool:
    """True iff ``row`` is eligible to be sent to an external embedding model."""
    return (
        row.visibility == VISIBILITY_PUBLIC
        and row.is_published is True
        and row.index_in_search is True
        and row.embeddable is True
    )


def resolve_ai_embedder() -> tuple[Any, int, str] | None:
    """Return ``(embedder, dim, model_key)`` from ``sm_ai.contracts``, or ``None``."""
    try:
        from sm_ai.contracts import AiNotConfiguredError, embedding_dim, resolve_embedder
    except ImportError:
        return None
    try:
        dim = int(embedding_dim())
        if dim <= 0:
            return None
        embedder = resolve_embedder()
    except AiNotConfiguredError:
        return None
    except Exception as exc:
        logger.warning("search: AI embedder unavailable (%s)", type(exc).__name__)
        return None
    model_key = str(getattr(embedder, "model_name", "") or type(embedder).__name__)[:120]
    return embedder, dim, model_key


def _extract_vectors(result: Any) -> list[list[float]]:
    embeddings = getattr(result, "embeddings", result)
    if not isinstance(embeddings, (list, tuple)) or not embeddings:
        return []
    first = embeddings[0]
    if isinstance(first, (int, float)):
        return [[float(v) for v in embeddings]]
    return [[float(v) for v in vec] for vec in embeddings]


async def _embed_texts(
    embedder: Any, texts: list[str], *, is_query: bool = False
) -> list[list[float]]:
    if is_query and hasattr(embedder, "embed_query"):
        result = await embedder.embed_query(texts[0])
        vectors = _extract_vectors(result)
        if vectors:
            return vectors
        if isinstance(result, (list, tuple)) and result and isinstance(result[0], (int, float)):
            return [[float(v) for v in result]]
        return []
    if hasattr(embedder, "embed_documents"):
        result = await embedder.embed_documents(texts)
        return _extract_vectors(result)
    if hasattr(embedder, "embed"):
        result = await embedder.embed(texts)
        return _extract_vectors(result)
    return []


async def embed_query_vector(query: str) -> tuple[list[float], int] | None:
    """Embed a search query string, returning ``(vector, dim)`` or ``None`` on failure."""
    resolved = resolve_ai_embedder()
    if resolved is None:
        return None
    embedder, dim, _ = resolved
    try:
        vectors = await _embed_texts(embedder, [query[:_MAX_EMBED_CHARS]], is_query=True)
    except Exception as exc:
        logger.warning(
            "search: query embedding failed (%s); falling back to keyword", type(exc).__name__
        )
        return None
    if not vectors or len(vectors[0]) != dim:
        return None
    return vectors[0], dim


async def delete_embeddings_for_doc_ids(
    db: AsyncSession,
    tenant_id: str,
    document_ids: list[int],
) -> None:
    """Explicitly remove embeddings for deleted/unpublished document IDs."""
    if not document_ids:
        return
    await db.execute(
        delete(SearchEmbeddingRow).where(
            col(SearchEmbeddingRow.tenant_id) == tenant_id,
            col(SearchEmbeddingRow.document_id).in_(document_ids),
        )
    )


async def sync_embedding_for_row(
    db: AsyncSession,
    row: SearchDocumentRow,
    *,
    resolved: tuple[Any, int, str] | None = None,
) -> bool:
    """Create, update, or remove the embedding for one ``SearchDocumentRow``."""
    if row.id is None:
        return False
    if not is_embeddable_row(row):
        await delete_embeddings_for_doc_ids(db, row.tenant_id, [row.id])
        return False

    active = resolved if resolved is not None else resolve_ai_embedder()
    if active is None:
        return False
    embedder, dim, model_key = active

    existing = (
        await db.execute(
            select(SearchEmbeddingRow).where(
                col(SearchEmbeddingRow.tenant_id) == row.tenant_id,
                col(SearchEmbeddingRow.document_id) == row.id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and existing.content_hash == row.content_hash and existing.dim == dim:
        return False

    text_input = _WS_RE.sub(" ", f"{row.title}\n{row.summary}\n{row.body}").strip()[
        :_MAX_EMBED_CHARS
    ]
    if not text_input:
        return False

    try:
        vectors = await _embed_texts(embedder, [text_input], is_query=False)
    except Exception as exc:
        logger.warning("search: document embedding failed (%s)", type(exc).__name__)
        return False
    if not vectors or len(vectors[0]) != dim:
        return False

    if existing is None:
        db.add(
            SearchEmbeddingRow(
                tenant_id=row.tenant_id,
                document_id=row.id,
                dim=dim,
                model_key=model_key,
                content_hash=row.content_hash,
                vector_json=vectors[0],
            )
        )
    else:
        existing.dim = dim
        existing.model_key = model_key
        existing.content_hash = row.content_hash
        existing.vector_json = vectors[0]
        db.add(existing)
    await db.flush()
    return True
