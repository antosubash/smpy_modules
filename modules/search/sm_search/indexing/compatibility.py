"""Data-compatibility checks (``SM033``) for optional semantic search."""

from __future__ import annotations

import logging
from typing import Any

from simple_module_core.modules.module import DataCompatibilityIssue
from simple_module_db.queries.stored_settings import get_overrides, settings_table_exists
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_search.core import constants
from sm_search.core.settings import SearchSettings, current_settings, load_persisted_settings
from sm_search.core.tenancy import all_tenants
from sm_search.indexing.embeddings import resolve_ai_embedder
from sm_search.models.embedding import SearchEmbeddingRow

logger = logging.getLogger(__name__)


async def has_pgvector_extension(db: AsyncSession) -> bool:
    """Return True iff the database is PostgreSQL with the ``vector`` extension installed."""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return False
    try:
        result = await db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector' LIMIT 1")
        )
        return result.scalar_one_or_none() is not None
    except (OperationalError, ProgrammingError):
        return False


async def _persisted_ai_embedding_dim(db: AsyncSession) -> int | None:
    """Read ``sm_ai.embedding_dim`` from ``settings_setting`` when services aren't hydrated."""
    try:
        if not await settings_table_exists(db):
            return None
        overrides = await get_overrides(db, constants.AI_PACKAGE)
    except (OperationalError, ProgrammingError):
        return None
    raw = overrides.get("embedding_dim")
    if raw is None:
        return None
    try:
        dim = int(raw[0])
    except (TypeError, ValueError):
        return None
    return dim if dim > 0 else None


async def check_search_compatibility(
    db: AsyncSession,
    *,
    settings: SearchSettings | None = None,
) -> list[DataCompatibilityIssue]:
    """Report ``SM033`` issues when semantic search is enabled with mismatched embeddings."""
    if settings is not None:
        cfg = settings
    else:
        try:
            persisted = await load_persisted_settings(db)
        except (OperationalError, ProgrammingError):
            persisted = None
        cfg = persisted or current_settings()
    if not cfg.semantic_enabled:
        return []

    issues: list[DataCompatibilityIssue] = []
    resolved = resolve_ai_embedder()
    target_dim = resolved[1] if resolved is not None else await _persisted_ai_embedding_dim(db)

    if target_dim is not None:
        try:
            stmt = all_tenants(select(col(SearchEmbeddingRow.dim)).distinct()).execution_options(
                all_tenants=True
            )
            dims = [int(d) for d in (await db.execute(stmt)).scalars().all() if d]
        except (OperationalError, ProgrammingError):
            dims = []
        mismatched = sorted({d for d in dims if d != target_dim})
        if mismatched:
            issues.append(
                DataCompatibilityIssue(
                    upgrade_id=constants.COMPAT_EMBEDDING_MISMATCH_ID,
                    severity="warning",
                    message=(
                        f"Stored search embeddings have dimension(s) {mismatched}, "
                        f"but AI settings specify embedding_dim={target_dim}."
                    ),
                    remediation_text="smpy search import --embeddings",
                )
            )

    bind: Any = db.get_bind()
    if (
        bind is not None
        and bind.dialect.name == "postgresql"
        and not await has_pgvector_extension(db)
    ):
        issues.append(
            DataCompatibilityIssue(
                upgrade_id=constants.COMPAT_PGVECTOR_MISSING_ID,
                severity="warning",
                message=(
                    "Semantic search is enabled on PostgreSQL without the pgvector "
                    "extension; falling back to JSON cosine similarity."
                ),
                remediation_text="CREATE EXTENSION IF NOT EXISTS vector;",
            )
        )

    return issues
