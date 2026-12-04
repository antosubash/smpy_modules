"""Security & lifecycle regression tests for Images' ``simple_module_search`` source."""

from __future__ import annotations

from pydantic import BaseModel
from sharing.models import Base as SharingBase
from simple_module_core.eventing.events import EventBus
from sm_images.contracts.events import ImageProcessed
from sm_images.core.search_source import SOURCE_ID, build_search_source
from sm_images.models.collection import Collection
from sm_images.models.enums import PromptScope, ReviewStatus, StepStatus, Visibility
from sm_images.models.image import Image
from sm_images.models.prompt import Prompt, PromptResult
from sm_images.module import ImagesModule
from sm_images.pipeline import registry as step_registry
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID
from sm_images.web.endpoints.api.pipeline import put_pipeline
from sm_images.web.schemas.pipeline import PipelineConfigIn
from sm_images.web.services import gallery
from sm_search.indexing.service import drain_outbox, reindex_source
from sm_search.models import Base as SearchBase
from sm_search.query.engine import search_public
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_extra_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)
    await conn.run_sync(SharingBase.metadata.create_all)


async def test_only_caption_step_and_never_unredacted_fallback(db: AsyncSession) -> None:
    """Finding #3: custom prompts and original unredacted text on CORRECTED results never index."""
    coll = Collection(
        slug="audit-col",
        name="Audit Collection",
        owner_id="alice",
        visibility=Visibility.PUBLIC,
    )
    db.add(coll)
    await db.flush()

    img = Image(
        collection_id=coll.id,
        storage_key="tenants/default/a.jpg",
        filename="a.jpg",
        content_type="image/jpeg",
        size_bytes=512,
        sha256="a" * 64,
    )
    custom_prompt = Prompt(
        collection_id=coll.id,
        name="Internal Notes",
        scope=PromptScope.IMAGE,
        instruction="Classify internal details",
    )
    db.add_all([img, custom_prompt])
    await db.flush()

    custom_res = PromptResult(
        prompt_id=custom_prompt.id,
        image_id=img.id,
        status=StepStatus.COMPLETED,
        result_text="CONFIDENTIAL_CUSTOM_PROMPT_OUTPUT",
        reviewed_data={"text": "CONFIDENTIAL_CUSTOM_REVIEWED"},
        review_status=ReviewStatus.CORRECTED,
    )
    corrected_caption = PromptResult(
        step=CAPTION_STEP_ID,
        image_id=img.id,
        status=StepStatus.COMPLETED,
        result_text="ORIGINAL_SENSITIVE_RAW_TEXT",
        result_data={"caption": "ORIGINAL_SENSITIVE_DATA_CAPTION"},
        reviewed_data={"caption": "Safe redacted caption"},
        review_status=ReviewStatus.CORRECTED,
    )
    db.add_all([custom_res, corrected_caption])
    await db.flush()

    src = build_search_source()
    docs = await src.get_document(db, "default", str(coll.id))
    assert len(docs) == 1
    body = docs[0].body
    assert "Safe redacted caption" in body
    assert "ORIGINAL_SENSITIVE_RAW_TEXT" not in body
    assert "ORIGINAL_SENSITIVE_DATA_CAPTION" not in body
    assert "CONFIDENTIAL_CUSTOM_PROMPT_OUTPUT" not in body
    assert "CONFIDENTIAL_CUSTOM_REVIEWED" not in body


async def test_withheld_unredacted_image_caption_not_indexed(db: AsyncSession) -> None:
    """Finding #4: images failing redaction.ready_clause(collection) are excluded from captions."""
    coll = Collection(
        slug="protected-col",
        name="Protected Survey",
        owner_id="alice",
        visibility=Visibility.PUBLIC,
        protect_originals=True,
    )
    db.add(coll)
    await db.flush()

    withheld_img = Image(
        collection_id=coll.id,
        storage_key="tenants/default/unredacted.jpg",
        filename="unredacted.jpg",
        content_type="image/jpeg",
        size_bytes=512,
        sha256="b" * 64,
    )
    db.add(withheld_img)
    await db.flush()
    db.add(
        PromptResult(
            step=CAPTION_STEP_ID,
            image_id=withheld_img.id,
            status=StepStatus.COMPLETED,
            reviewed_data={"caption": "UNREDACTED_WITHHELD_CAPTION"},
            review_status=ReviewStatus.ACCEPTED,
        )
    )
    await db.flush()

    src = build_search_source()
    docs = await src.get_document(db, "default", str(coll.id))
    assert len(docs) == 1
    assert "UNREDACTED_WITHHELD_CAPTION" not in docs[0].body


async def test_gallery_delete_enqueues_collection_reindex(db: AsyncSession) -> None:
    """Finding #6: deleting an image enqueues collection update and removes caption after drain."""
    await _ensure_extra_tables(db)
    coll = Collection(
        slug="delete-cap-col",
        name="Delete Caption Col",
        owner_id="alice",
        visibility=Visibility.PUBLIC,
    )
    db.add(coll)
    await db.flush()
    img = Image(
        collection_id=coll.id,
        storage_key="tenants/default/del.jpg",
        filename="del.jpg",
        content_type="image/jpeg",
        size_bytes=512,
        sha256="c" * 64,
    )
    db.add(img)
    await db.flush()
    db.add(
        PromptResult(
            step=CAPTION_STEP_ID,
            image_id=img.id,
            status=StepStatus.COMPLETED,
            reviewed_data={"caption": "TransientButterflyCaption"},
            review_status=ReviewStatus.ACCEPTED,
        )
    )
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)
    assert (await search_public(db, "default", "TransientButterflyCaption", [src])).total == 1

    await gallery.delete(db, coll, img)
    await drain_outbox(db, {SOURCE_ID: src}, tenant_id="default")
    assert (await search_public(db, "default", "TransientButterflyCaption", [src])).total == 0


def test_worker_register_event_handlers_registers_when_app_is_none() -> None:
    """Finding #8: worker processes (app=None) still subscribe to ImageProcessed."""
    bus = EventBus()
    ImagesModule().register_event_handlers(bus, app=None)
    assert bus._emitter.listeners(bus._event_key(ImageProcessed))


async def test_put_pipeline_enabling_display_mutator_revokes_captions(
    db: AsyncSession, monkeypatch
) -> None:
    """Pass 2 #1: enabling a display mutator via put_pipeline purges withheld captions on drain."""
    await _ensure_extra_tables(db)
    coll = Collection(
        slug="pipe-col",
        name="Pipeline Survey",
        owner_id="alice",
        visibility=Visibility.PUBLIC,
        pipeline_config={"steps": {"exif": {"enabled": True}}},
    )
    db.add(coll)
    await db.flush()
    img = Image(
        collection_id=coll.id,
        storage_key="tenants/default/pipe.jpg",
        filename="pipe.jpg",
        content_type="image/jpeg",
        size_bytes=512,
        sha256="d" * 64,
    )
    db.add(img)
    await db.flush()
    db.add(
        PromptResult(
            step=CAPTION_STEP_ID,
            image_id=img.id,
            status=StepStatus.COMPLETED,
            reviewed_data={"caption": "PreMutatorVisibleCaption"},
            review_status=ReviewStatus.ACCEPTED,
        )
    )
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)
    assert (await search_public(db, "default", "PreMutatorVisibleCaption", [src])).total == 1

    # Register a fake display-mutator step and enable it via put_pipeline.
    class _EmptyParams(BaseModel):
        pass

    class _FakeMutator:
        id = "fake_blur"
        version = 1
        queue = "images"
        requires: tuple[str, ...] = ()
        mutates_display = True

        def params_schema(self) -> type[BaseModel]:
            return _EmptyParams

    orig_get = step_registry.get_step
    monkeypatch.setattr(
        step_registry,
        "get_step",
        lambda sid: _FakeMutator() if sid == "fake_blur" else orig_get(sid),
    )
    await put_pipeline(
        PipelineConfigIn(steps={"fake_blur": {"enabled": True}}),
        collection=coll,
        db=db,
    )
    await drain_outbox(db, {SOURCE_ID: src}, tenant_id="default")
    assert (await search_public(db, "default", "PreMutatorVisibleCaption", [src])).total == 0
