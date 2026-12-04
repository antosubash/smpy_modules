"""SQLModel tables owned by ``simple_module_search``."""

from __future__ import annotations

from sm_search.models._base import Base
from sm_search.models.document import SearchDocumentRow
from sm_search.models.embedding import SearchEmbeddingRow
from sm_search.models.outbox import SearchOutboxRow

__all__ = [
    "Base",
    "SearchDocumentRow",
    "SearchEmbeddingRow",
    "SearchOutboxRow",
]
