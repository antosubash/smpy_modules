"""Tests for Records's optional ``simple_module_search`` source."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from simple_module_core.eventing.events import EventBus
from sm_records.contracts.events import RecordCreated
from sm_records.core import constants
from sm_records.core.search_source import (
    SOURCE_ID,
    build_search_source,
    register_search_source_if_installed,
)
from sm_records.models import RecordStatus
from sm_records.module import RecordsModule
from sm_search.contracts import get_search_source
from sm_search.indexing.service import reindex_source
from sm_search.models import Base as SearchBase
from sm_search.query.engine import search_admin, search_public
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_search_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_search_source_if_installed(app)
    RecordsModule().register_search_sources(app)

    src = get_search_source(app, SOURCE_ID)
    assert src is not None
    assert src.id == "records"
    assert src.read_permissions == (constants.PERM_VIEW, constants.PERM_EDIT)
    assert src.draft_permissions == ()


async def test_only_public_published_records_indexed_and_never_embeddable(
    db: AsyncSession, make_type, make_record
) -> None:
    pub_type = await make_type(
        "publications",
        [{"key": "title", "type": "text"}, {"key": "abstract", "type": "text"}],
        is_public=True,
        display_field="title",
    )
    priv_type = await make_type(
        "contact_submissions",
        [{"key": "email", "type": "text"}, {"key": "message", "type": "text"}],
        is_public=False,
    )

    pub_rec = await make_record(
        pub_type,
        {
            "title": "Energy Transitions 2030",
            "abstract": "<p>Clean grid pathways</p>",
            "sm_ip": "192.168.1.99",
            "_orphaned": {"legacy_ssn": "SECRET_ORPHANED_FIELD_VALUE"},
            "undeclared_blob": "UNDECLARED_SECRET_VALUE",
        },
        status=RecordStatus.PUBLISHED,
        display_title="Energy Transitions 2030",
    )
    draft_rec = await make_record(
        pub_type,
        {"title": "Unpublished Draft Report", "abstract": "Secret draft"},
        status=RecordStatus.DRAFT,
        display_title="Unpublished Draft Report",
    )
    deleted_rec = await make_record(
        pub_type,
        {"title": "Deleted Report", "abstract": "Gone"},
        status=RecordStatus.PUBLISHED,
        display_title="Deleted Report",
        is_deleted=True,
    )
    priv_rec = await make_record(
        priv_type,
        {"email": "private-user@example.com", "message": "Confidential inquiry"},
        status=RecordStatus.PUBLISHED,
        display_title="Confidential inquiry",
    )

    src = build_search_source()
    docs = [d async for d in src.iter_documents(db, "default")]
    doc_ids = {d.doc_id for d in docs}

    assert f"publications:{pub_rec.uuid}" in doc_ids
    assert f"publications:{draft_rec.uuid}" not in doc_ids
    assert f"publications:{deleted_rec.uuid}" not in doc_ids
    assert f"contact_submissions:{priv_rec.uuid}" not in doc_ids

    doc = docs[0]
    assert doc.visibility == "public"
    assert doc.is_published is True
    assert doc.embeddable is False
    assert "Clean grid pathways" in doc.body
    assert "<p>" not in doc.body
    assert "192.168.1.99" not in doc.body
    assert "SECRET_ORPHANED_FIELD_VALUE" not in doc.body
    assert "UNDECLARED_SECRET_VALUE" not in doc.body

    assert len(await src.get_document(db, "default", f"publications:{pub_rec.uuid}")) == 1
    assert await src.get_document(db, "default", f"contact_submissions:{priv_rec.uuid}") == []
    assert await src.get_document(db, "default", f"publications:{draft_rec.uuid}") == []
    assert await src.get_document(db, "default", "malformed-id") == []


async def test_allowed_roles_enforced_in_admin_search(
    db: AsyncSession, make_type, make_record
) -> None:
    await _ensure_search_tables(db)
    open_type = await make_type(
        "datasets",
        [{"key": "title", "type": "text"}],
        is_public=True,
        allowed_roles=[],
    )
    role_type = await make_type(
        "restricted_reports",
        [{"key": "title", "type": "text"}],
        is_public=True,
        allowed_roles=["researcher"],
    )
    r_open = await make_record(
        open_type,
        {"title": "Climate Dataset"},
        status=RecordStatus.PUBLISHED,
        display_title="Climate Dataset",
    )
    r_role = await make_record(
        role_type,
        {"title": "Climate Restricted Report"},
        status=RecordStatus.PUBLISHED,
        display_title="Climate Restricted Report",
    )

    src = build_search_source()
    await reindex_source(db, "default", src)

    # Public search sees both public published types.
    pub_resp = await search_public(db, "default", "Climate", [src])
    assert pub_resp.total == 2

    # Admin user without "researcher" role sees only open_type (zero facet leakage).
    viewer = SimpleNamespace(id="u1", roles=["viewer"])
    v_resp = await search_admin(db, "default", "Climate", [src], {constants.PERM_VIEW}, viewer)
    assert [h.doc_id for h in v_resp.hits] == [f"datasets:{r_open.uuid}"]
    assert [(f.source_id, f.count) for f in v_resp.facets] == [(SOURCE_ID, 1)]

    # Admin user with "researcher" role sees both.
    researcher = SimpleNamespace(id="u2", roles=["researcher"])
    r_resp = await search_admin(
        db, "default", "Climate", [src], {constants.PERM_VIEW}, researcher
    )
    assert {h.doc_id for h in r_resp.hits} == {
        f"datasets:{r_open.uuid}",
        f"restricted_reports:{r_role.uuid}",
    }

    # Finding #7 + Pass 2 #2: explicit records.type.<key> grant admits viewer even when
    # principal carries raw empty `.permissions = ()` (like real UserContext).
    grantee = SimpleNamespace(id="u3", roles=["viewer"], permissions=())
    g_resp = await search_admin(
        db,
        "default",
        "Climate",
        [src],
        {constants.PERM_VIEW, f"{constants.PERM_TYPE_PREFIX}restricted_reports"},
        grantee,
    )
    assert {h.doc_id for h in g_resp.hits} == {
        f"datasets:{r_open.uuid}",
        f"restricted_reports:{r_role.uuid}",
    }


def test_worker_register_event_handlers_registers_when_app_is_none() -> None:
    """Finding #8: worker processes (app=None) still subscribe to RecordCreated."""
    bus = EventBus()
    RecordsModule().register_event_handlers(bus, app=None)
    assert bus._emitter.listeners(bus._event_key(RecordCreated))
