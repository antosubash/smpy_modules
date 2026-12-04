"""Tests for ``sm_search.contracts`` registry validation and outbox enqueue helpers."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from sm_search.contracts import (
    clear_search_sources,
    enqueue_delete,
    enqueue_reindex_source,
    enqueue_upsert,
    get_search_source,
    list_search_sources,
    register_search_source,
)
from sm_search.core import constants
from sm_search.core.tenancy import tenant_scope
from sm_search.models.outbox import SearchOutboxRow
from sqlalchemy import select
from sqlmodel import col

from tests.conftest import make_memory_source


def test_registry_register_list_get_clear() -> None:
    app = FastAPI()
    assert list_search_sources(app) == ()
    assert get_search_source(app, "articles") is None

    src_a = make_memory_source("articles", {})
    src_b = make_memory_source("pages", {})
    register_search_source(app, src_a)
    register_search_source(app, src_b)

    assert [s.id for s in list_search_sources(app)] == ["articles", "pages"]
    assert get_search_source(app, "articles") is src_a

    src_a2 = make_memory_source("articles", {}, label="News Articles")
    register_search_source(app, src_a2, replace=True)
    assert get_search_source(app, "articles") is src_a2

    with pytest.raises(ValueError, match="already registered"):
        register_search_source(app, src_a, replace=False)

    clear_search_sources(app)
    assert list_search_sources(app) == ()


@pytest.mark.parametrize(
    "bad_id",
    ["", "a", "Articles", "1abc", "bad space", "bad.dot", "trailing-", "a" * 49],
)
def test_registry_rejects_invalid_source_id(bad_id: str) -> None:
    app = FastAPI()
    src = make_memory_source(bad_id, {})
    with pytest.raises(ValueError, match="Invalid search source id"):
        register_search_source(app, src)


async def test_outbox_enqueue_helpers(db_session) -> None:
    await enqueue_upsert(db_session, "default", "articles", "42")
    await enqueue_delete(db_session, "default", "articles", "99")
    await enqueue_reindex_source(db_session, "default", "articles")
    await db_session.commit()

    with tenant_scope("default"):
        rows = list(
            (
                await db_session.execute(
                    select(SearchOutboxRow).order_by(col(SearchOutboxRow.id).asc())
                )
            ).scalars()
        )

    assert [(r.source_id, r.doc_id, r.action) for r in rows] == [
        ("articles", "42", constants.OUTBOX_ACTION_UPSERT),
        ("articles", "99", constants.OUTBOX_ACTION_DELETE),
        ("articles", "", constants.OUTBOX_ACTION_REINDEX),
    ]
