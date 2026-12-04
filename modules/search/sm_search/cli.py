"""CLI helpers for managing the search index (import, flush, status, pause, resume)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from sm_search.contracts.types import IndexStatus, SearchSource
from sm_search.core.settings import SearchSettings, current_settings
from sm_search.core.tenancy import DEFAULT_TENANT
from sm_search.indexing.service import flush_index, get_index_status, reindex_source


async def run_import(
    db: AsyncSession,
    sources: Sequence[SearchSource],
    *,
    tenant_id: str = DEFAULT_TENANT,
    source_id: str | None = None,
    with_embeddings: bool = False,
) -> dict[str, int]:
    """Reindex all (or one) registered sources for ``tenant_id``."""
    selected = [s for s in sources if source_id is None or s.id == source_id]
    results: dict[str, int] = {}
    for source in selected:
        results[source.id] = await reindex_source(
            db, tenant_id, source, with_embeddings=with_embeddings
        )
    return results


async def run_flush(
    db: AsyncSession,
    *,
    tenant_id: str = DEFAULT_TENANT,
    source_id: str | None = None,
) -> int:
    """Flush indexed documents for ``tenant_id`` (optionally one source)."""
    return await flush_index(db, tenant_id, source_id=source_id)


async def run_status(
    db: AsyncSession,
    sources: Sequence[SearchSource],
    *,
    tenant_id: str = DEFAULT_TENANT,
    settings: SearchSettings | None = None,
) -> IndexStatus:
    """Return :class:`IndexStatus` for ``tenant_id``."""
    return await get_index_status(db, tenant_id, sources, settings=settings)


def set_indexing_paused(settings: SearchSettings, paused: bool) -> SearchSettings:
    """Update ``indexing_paused`` in-place on ``settings`` and return it."""
    settings.indexing_paused = paused
    return settings


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for ``smpy search <subcommand>``."""
    parser = argparse.ArgumentParser(prog="smpy search", description="Manage the search index.")
    sub = parser.add_subparsers(dest="command", required=True)

    imp = sub.add_parser("import", help="Reindex registered search sources.")
    imp.add_argument("--source", dest="source_id", default=None)
    imp.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)
    imp.add_argument("--embeddings", action="store_true", default=False)

    fls = sub.add_parser("flush", help="Delete indexed documents.")
    fls.add_argument("--source", dest="source_id", default=None)
    fls.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)

    st = sub.add_parser("status", help="Show index counts and outbox status.")
    st.add_argument("--tenant", dest="tenant_id", default=DEFAULT_TENANT)

    sub.add_parser("pause", help="Pause background outbox draining.")
    sub.add_parser("resume", help="Resume background outbox draining.")
    return parser


def format_status(status: IndexStatus) -> str:
    """Format :class:`IndexStatus` for terminal output."""
    lines = [
        f"Documents: {status.total_documents} total ({status.public_documents} public)",
        f"Embeddings: {status.embedded_documents}",
        f"Outbox: {status.pending_outbox} pending, {status.failed_outbox} failed",
        f"Paused: {status.indexing_paused} | Semantic: {status.semantic_enabled}",
    ]
    for src in status.sources:
        lines.append(f"  - {src.source_id} ({src.label}): {src.count}")
    return "\n".join(lines)


def pause_current() -> bool:
    """Pause background indexing on the active settings container."""
    set_indexing_paused(current_settings(), True)
    return True


def resume_current() -> bool:
    """Resume background indexing on the active settings container."""
    set_indexing_paused(current_settings(), False)
    return False
