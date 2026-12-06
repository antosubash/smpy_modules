"""Tests for Images's optional ``simple_module_search`` source."""

from __future__ import annotations

from fastapi import FastAPI
from sharing.models import Base as SharingBase
from simple_module_core.access.resources import ResourcePrincipal
from sm_images.core import constants
from sm_images.core.search_source import (
    SOURCE_ID,
    build_search_source,
    register_search_source_if_installed,
)
from sm_images.models.collection import Collection
from sm_images.models.enums import ReviewStatus, StepStatus, Visibility
from sm_images.models.image import Image
from sm_images.models.prompt import PromptResult
from sm_images.module import ImagesModule
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID
from sm_search.contracts import get_search_source
from sm_search.indexing.service import reindex_source
from sm_search.models import Base as SearchBase
from sm_search.query.engine import search_admin, search_public
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_extra_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)
    await conn.run_sync(SharingBase.metadata.create_all)


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_search_source_if_installed(app)
    ImagesModule().register_search_sources(app)

    src = get_search_source(app, SOURCE_ID)
    assert src is not None
    assert src.id == "images"
    assert src.read_permissions == (constants.PERM_VIEW, constants.PERM_MANAGE)
    assert src.sql_visibility_filter is not None


async def test_collection_extraction_reviewed_captions_and_zero_pii(db: AsyncSession) -> None:
    pub = Collection(
        slug="alpine-survey",
        name="Alpine Survey",
        description="High-altitude meadows",
        owner_id="owner-secret-alice",
        visibility=Visibility.PUBLIC,
    )
    priv = Collection(
        slug="private-field",
        name="Private Field Notes",
        description="Internal field photos",
        owner_id="owner-secret-alice",
        visibility=Visibility.PRIVATE,
    )
    deleted = Collection(
        slug="deleted-col",
        name="Deleted Collection",
        owner_id="owner-secret-alice",
        visibility=Visibility.PUBLIC,
        is_deleted=True,
    )
    db.add_all([pub, priv, deleted])
    await db.flush()

    img = Image(
        collection_id=pub.id,
        storage_key="tenants/default/secret/original-123.jpg",
        filename="IMG_0001.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        sha256="0" * 64,
        created_by="uploader-secret-bob",
    )
    db.add(img)
    await db.flush()

    accepted = PromptResult(
        step=CAPTION_STEP_ID,
        image_id=img.id,
        status=StepStatus.COMPLETED,
        result_data={"caption": "Raw caption"},
        reviewed_data={"caption": "Accepted alpine wildflower"},
        review_status=ReviewStatus.ACCEPTED,
    )
    unreviewed_img = Image(
        collection_id=pub.id,
        storage_key="tenants/default/secret/original-456.jpg",
        filename="IMG_0002.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        sha256="1" * 64,
        created_by="uploader-secret-bob",
    )
    db.add(unreviewed_img)
    await db.flush()
    unreviewed = PromptResult(
        step=CAPTION_STEP_ID,
        image_id=unreviewed_img.id,
        status=StepStatus.COMPLETED,
        result_data={"caption": "Unreviewed hallucination"},
        review_status=ReviewStatus.UNREVIEWED,
    )
    db.add_all([accepted, unreviewed])
    await db.flush()

    src = build_search_source()
    docs = [d async for d in src.iter_documents(db, "default")]
    by_id = {d.doc_id: d for d in docs}

    assert str(pub.id) in by_id
    assert str(priv.id) in by_id
    assert str(deleted.id) not in by_id

    pub_doc = by_id[str(pub.id)]
    assert pub_doc.visibility == "public"
    assert pub_doc.is_published is True
    assert pub_doc.embeddable is True
    assert pub_doc.owner_id is None
    assert pub_doc.url == "/images/c/alpine-survey"
    assert "Accepted alpine wildflower" in pub_doc.body
    assert "Unreviewed hallucination" not in pub_doc.body
    assert "owner-secret-alice" not in pub_doc.body
    assert "uploader-secret-bob" not in pub_doc.body
    assert "original-123.jpg" not in pub_doc.body

    priv_doc = by_id[str(priv.id)]
    assert priv_doc.visibility == "private"
    assert priv_doc.is_published is False
    assert priv_doc.embeddable is False
    assert priv_doc.url == ""


async def test_sql_visibility_filter_enforces_policy(db: AsyncSession) -> None:
    await _ensure_extra_tables(db)
    pub = Collection(
        slug="pub-glacier",
        name="Glacier Public",
        owner_id="alice",
        visibility=Visibility.PUBLIC,
    )
    internal = Collection(
        slug="int-glacier",
        name="Glacier Internal",
        owner_id="alice",
        visibility=Visibility.INTERNAL,
    )
    priv = Collection(
        slug="priv-glacier",
        name="Glacier Private",
        owner_id="alice",
        visibility=Visibility.PRIVATE,
    )
    db.add_all([pub, internal, priv])
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)

    # Public search sees only PUBLIC collection.
    pub_resp = await search_public(db, "default", "Glacier", [src])
    assert [h.doc_id for h in pub_resp.hits] == [str(pub.id)]

    # Stranger with images.view sees PUBLIC + INTERNAL, never PRIVATE (nor in facet count).
    bob = ResourcePrincipal(user_id="bob", permissions=frozenset({constants.PERM_VIEW}))
    bob_resp = await search_admin(db, "default", "Glacier", [src], {constants.PERM_VIEW}, bob)
    assert {h.doc_id for h in bob_resp.hits} == {str(pub.id), str(internal.id)}
    assert bob_resp.total == 2
    assert [(f.source_id, f.count) for f in bob_resp.facets] == [(SOURCE_ID, 2)]

    # Owner alice sees all 3.
    alice = ResourcePrincipal(user_id="alice", permissions=frozenset({constants.PERM_VIEW}))
    alice_resp = await search_admin(db, "default", "Glacier", [src], {constants.PERM_VIEW}, alice)
    assert alice_resp.total == 3

    # Manager with images.manage sees all 3 even if not owner.
    mgr = ResourcePrincipal(user_id="carol", permissions=frozenset({constants.PERM_MANAGE}))
    mgr_resp = await search_admin(db, "default", "Glacier", [src], {constants.PERM_MANAGE}, mgr)
    assert mgr_resp.total == 3
