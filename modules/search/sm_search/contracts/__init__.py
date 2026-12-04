"""Public Python contract for ``simple_module_search``."""

from __future__ import annotations

from sm_search.contracts.outbox import (
    enqueue_delete,
    enqueue_reindex_source,
    enqueue_upsert,
    resolve_session_factory,
)
from sm_search.contracts.registry import (
    clear_search_sources,
    get_search_source,
    list_search_sources,
    register_search_source,
)
from sm_search.contracts.types import (
    IndexStatus,
    SearchDocument,
    SearchHit,
    SearchResponse,
    SearchSource,
    SourceFacet,
    Visibility,
)

__all__ = [
    "IndexStatus",
    "SearchDocument",
    "SearchHit",
    "SearchResponse",
    "SearchSource",
    "SourceFacet",
    "Visibility",
    "clear_search_sources",
    "enqueue_delete",
    "enqueue_reindex_source",
    "enqueue_upsert",
    "get_search_source",
    "list_search_sources",
    "register_search_source",
    "resolve_session_factory",
]
