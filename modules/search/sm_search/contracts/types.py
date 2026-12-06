"""Public contract types for ``simple_module_search``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

Visibility = Literal["public", "internal", "private"]


@dataclass(frozen=True, slots=True)
class SearchDocument:
    """Normalized document emitted by a registered :class:`SearchSource`."""

    source_id: str
    doc_id: str
    tenant_id: str
    locale: str
    title: str
    summary: str
    body: str
    url: str
    admin_url: str
    visibility: Visibility
    is_published: bool
    index_in_search: bool = True
    owner_id: str | None = None
    required_permission: str | None = None
    allowed_roles: tuple[str, ...] = ()
    facets: Mapping[str, str | list[str]] = field(default_factory=dict)
    sort_date: datetime | None = None
    embeddable: bool = True

    def __post_init__(self) -> None:
        if self.sort_date is not None:
            value = self.sort_date
            if value.utcoffset() is None:
                # SQLite drops timezone information from UTC source timestamps.
                value = value.replace(tzinfo=UTC)
            object.__setattr__(self, "sort_date", value.astimezone(UTC))


@dataclass(frozen=True, slots=True)
class SearchSource:
    """Descriptor registered by a module or host to contribute searchable documents."""

    id: str
    label: str
    label_key: str
    searchable_fields: tuple[str, ...]
    filterable_fields: tuple[str, ...]
    sortable_fields: tuple[str, ...]
    read_permissions: tuple[str, ...]
    draft_permissions: tuple[str, ...]
    iter_documents: Callable[[AsyncSession, str], AsyncIterator[SearchDocument]]
    get_document: Callable[[AsyncSession, str, str], Awaitable[list[SearchDocument]]]
    sql_visibility_filter: Callable[[Any, Any], Any] | None = None


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One ranked result returned by an admin or public search query."""

    source_id: str
    doc_id: str
    locale: str
    title: str
    snippet: str
    url: str
    admin_url: str
    visibility: str
    is_published: bool
    score: float
    facets: Mapping[str, Any] = field(default_factory=dict)
    sort_date: datetime | None = None


@dataclass(frozen=True, slots=True)
class SourceFacet:
    """Authorized document count for one source."""

    source_id: str
    label: str
    label_key: str
    count: int


@dataclass(frozen=True, slots=True)
class SearchResponse:
    """Paginated search results plus authorized source facet counts."""

    query: str
    total: int
    limit: int
    offset: int
    mode: Literal["keyword", "hybrid"]
    hits: tuple[SearchHit, ...] = ()
    facets: tuple[SourceFacet, ...] = ()


@dataclass(frozen=True, slots=True)
class IndexStatus:
    """Operational summary of the search index for a tenant."""

    total_documents: int
    public_documents: int
    embedded_documents: int
    pending_outbox: int
    failed_outbox: int
    indexing_paused: bool
    semantic_enabled: bool
    sources: tuple[SourceFacet, ...] = ()
