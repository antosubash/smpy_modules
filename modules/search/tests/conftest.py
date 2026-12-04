"""Shared fixtures for ``simple_module_search`` unit tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from simple_module_db import init_db
from simple_module_db.models.listeners import attach_session_listeners
from simple_module_db.queries.stored_settings import Base as SettingsBase
from sm_search.contracts.types import SearchDocument, SearchSource, Visibility
from sm_search.core import settings as search_settings
from sm_search.core.tenancy import install_guard
from sm_search.models import Base
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
async def db_session(tmp_path) -> AsyncIterator[AsyncSession]:
    """Fresh SQLite database with search tables and fail-closed tenancy guard."""
    search_settings.reset()
    db_file = tmp_path / "search_test.db"
    state = init_db(f"sqlite+aiosqlite:///{db_file}")
    attach_session_listeners(state.sync_session_class)
    install_guard(state.sync_session_class)
    async with state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(SettingsBase.metadata.create_all)
    try:
        async with state.session_factory() as session:
            yield session
    finally:
        await state.engine.dispose()
        search_settings.reset()


def make_doc(
    *,
    source_id: str = "articles",
    doc_id: str = "1",
    tenant_id: str = "default",
    locale: str = "en",
    title: str = "Hello World",
    summary: str = "A short summary",
    body: str = "Full body text for search indexing.",
    url: str = "/news/hello",
    admin_url: str = "/admin/news/articles/1/edit",
    visibility: Visibility = "public",
    is_published: bool = True,
    index_in_search: bool = True,
    owner_id: str | None = None,
    required_permission: str | None = None,
    allowed_roles: tuple[str, ...] = (),
    embeddable: bool = True,
    sort_date: datetime | None = None,
) -> SearchDocument:
    return SearchDocument(
        source_id=source_id,
        doc_id=doc_id,
        tenant_id=tenant_id,
        locale=locale,
        title=title,
        summary=summary,
        body=body,
        url=url,
        admin_url=admin_url,
        visibility=visibility,
        is_published=is_published,
        index_in_search=index_in_search,
        owner_id=owner_id,
        required_permission=required_permission,
        allowed_roles=allowed_roles,
        embeddable=embeddable,
        sort_date=sort_date or datetime(2026, 1, 15, tzinfo=UTC),
    )


def make_memory_source(
    source_id: str,
    docs_by_tenant: dict[str, list[SearchDocument]],
    *,
    label: str | None = None,
    read_permissions: tuple[str, ...] = ("articles.view",),
    draft_permissions: tuple[str, ...] = ("articles.edit",),
    sql_visibility_filter=None,
) -> SearchSource:
    async def iter_documents(_db: AsyncSession, tenant_id: str) -> AsyncIterator[SearchDocument]:
        for doc in docs_by_tenant.get(tenant_id, []):
            yield doc

    async def get_document(_db: AsyncSession, tenant_id: str, doc_id: str) -> list[SearchDocument]:
        return [d for d in docs_by_tenant.get(tenant_id, []) if d.doc_id == doc_id]

    return SearchSource(
        id=source_id,
        label=label or source_id.title(),
        label_key=f"{source_id}.label",
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("locale",),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=read_permissions,
        draft_permissions=draft_permissions,
        iter_documents=iter_documents,
        get_document=get_document,
        sql_visibility_filter=sql_visibility_filter,
    )
