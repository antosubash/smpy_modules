"""Tests for Images's optional ``simple_module_chat`` provider."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from sm_ai.contracts import AiRequestContext
from sm_chat.agent.toolset import CompositeChatToolset
from sm_chat.contracts import ChatContext, get_chat_provider
from sm_images.core import constants
from sm_images.core.chat_provider import PROVIDER_ID, register_chat_provider_if_installed
from sm_images.core.tenancy import tenant_scope
from sm_images.models.collection import Collection
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.models.image import Image
from sm_images.models.prompt import PromptResult
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import make_db_state


def _run_ctx(
    session: AsyncSession,
    *,
    tenant_id: str = "default",
    permissions: frozenset[str] = frozenset({constants.PERM_VIEW}),
) -> RunContext[ChatContext]:
    ai_ctx = AiRequestContext(
        tenant_id=tenant_id,
        user_id="user-1",
        roles=frozenset(),
        permissions=permissions,
        session=session,
    )
    return RunContext(
        deps=ChatContext(ai_context=ai_ctx),
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=False,
    )


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    register_chat_provider_if_installed(app)

    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None
    assert provider.id == "images"
    assert provider.title == "Images"
    assert len(provider.suggested_prompts) >= 1


async def test_permission_gating_and_read_only_surface(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    assert await composite.get_tools(_run_ctx(db, permissions=frozenset())) == {}

    tools = await composite.get_tools(_run_ctx(db, permissions=frozenset({constants.PERM_VIEW})))
    assert set(tools) == {
        "images__list_collections",
        "images__get_collection_summary",
        "images__search_images",
    }


async def test_collection_summary_caption_coverage_and_no_pii_leak(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    composite = CompositeChatToolset(app=app)

    coll = Collection(
        slug="field-survey",
        name="Field Survey",
        owner_id="uploader-secret-email@example.com",
        image_count=2,
    )
    db.add(coll)
    await db.flush()

    img1 = Image(
        collection_id=coll.id,
        storage_key="private/originals/secret-key-1.jpg",
        display_key="private/display/secret-disp-1.jpg",
        filename="river-bank.jpg",
        content_type="image/jpeg",
        size_bytes=1024,
        processed_generation=1,
        processing_generation=1,
    )
    img2 = Image(
        collection_id=coll.id,
        storage_key="private/originals/secret-key-2.jpg",
        filename="forest-trail.jpg",
        content_type="image/jpeg",
        size_bytes=2048,
        processed_generation=0,
        processing_generation=1,
    )
    db.add_all([img1, img2])
    await db.flush()

    db.add(
        PromptResult(
            step=CAPTION_STEP_ID,
            image_id=img1.id,
            status=StepStatus.COMPLETED,
            review_status=ReviewStatus.ACCEPTED,
            reviewed_data={"caption": "Wide river bank at sunrise"},
            reviewed_by="reviewer-secret@example.com",
        )
    )
    await db.flush()

    # Non-owner viewer cannot see another owner's private collection
    other_ctx = _run_ctx(db)
    other_tools = await composite.get_tools(other_ctx)
    assert (
        await composite.call_tool(
            "images__list_collections", {}, other_ctx, other_tools["images__list_collections"]
        )
        == []
    )
    assert (
        await composite.call_tool(
            "images__search_images", {}, other_ctx, other_tools["images__search_images"]
        )
        == []
    )

    # Manager (images.manage) sees the collection without exposing owner/uploader PII
    ctx = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_MANAGE}))
    tools = await composite.get_tools(ctx)

    collections = await composite.call_tool(
        "images__list_collections", {}, ctx, tools["images__list_collections"]
    )
    assert len(collections) == 1
    assert collections[0]["slug"] == "field-survey"
    assert collections[0]["admin_url"] == f"/admin/images/{coll.id}"
    assert "owner_id" not in collections[0]

    summary = await composite.call_tool(
        "images__get_collection_summary",
        {"collection_id": str(coll.id)},
        ctx,
        tools["images__get_collection_summary"],
    )
    assert summary["total"] == 2
    assert summary["captioned"] == 1
    assert summary["missing_caption"] == 1
    assert summary["by_status"] == {"accepted": 1, "processing": 1}
    assert summary["admin_url"] == f"/admin/images/{coll.id}"

    matches = await composite.call_tool(
        "images__search_images",
        {"collection_id": str(coll.id), "query": "sunrise"},
        ctx,
        tools["images__search_images"],
    )
    assert len(matches) == 1
    row = matches[0]
    assert row["filename"] == "river-bank.jpg"
    assert row["caption"] == "Wide river bank at sunrise"
    assert row["status"] == "accepted"
    assert row["admin_url"] == f"/admin/images/images/{img1.id}"

    # Strict privacy: never leak storage keys, original URLs, or uploader/reviewer PII.
    serialized = str(row)
    assert "storage_key" not in row
    assert "display_key" not in row
    assert "owner_id" not in row
    assert "reviewed_by" not in row
    assert "original" not in serialized
    assert "example.com" not in serialized


@pytest.mark.unbound_tenant
async def test_tenant_isolation_blocks_cross_tenant_reads() -> None:
    state = await make_db_state()
    try:
        app = FastAPI()
        register_chat_provider_if_installed(app)
        composite = CompositeChatToolset(app=app)

        async with state.session_factory() as session_a:
            with tenant_scope("tenant-a"):
                coll_a = Collection(
                    slug="tenant-a-photos",
                    name="Tenant A Photos",
                    owner_id="owner-a",
                    image_count=1,
                )
                session_a.add(coll_a)
                await session_a.flush()
                session_a.add(
                    Image(
                        collection_id=coll_a.id,
                        storage_key="a/orig.jpg",
                        filename="secret-a.jpg",
                        content_type="image/jpeg",
                        size_bytes=512,
                    )
                )
                await session_a.commit()
                coll_a_id = coll_a.id

        async with state.session_factory() as session_b:
            ctx_b = _run_ctx(session_b, tenant_id="tenant-b")
            tools = await composite.get_tools(ctx_b)
            colls_b = await composite.call_tool(
                "images__list_collections", {}, ctx_b, tools["images__list_collections"]
            )
            summary_b = await composite.call_tool(
                "images__get_collection_summary",
                {"collection_id": str(coll_a_id)},
                ctx_b,
                tools["images__get_collection_summary"],
            )
            search_b = await composite.call_tool(
                "images__search_images", {}, ctx_b, tools["images__search_images"]
            )
            assert colls_b == []
            assert summary_b == {"error": "Collection not found"}
            assert search_b == []
            provider = get_chat_provider(app, PROVIDER_ID)
            assert provider is not None and provider.context_resolver is not None
            assert (
                await provider.context_resolver(
                    ctx_b.deps, f"{constants.VIEW_PREFIX}/{coll_a_id}"
                )
                is None
            )
    finally:
        await state.engine.dispose()


async def test_context_resolver_checks_policy_and_omits_pii(db: AsyncSession) -> None:
    app = FastAPI()
    register_chat_provider_if_installed(app)
    provider = get_chat_provider(app, PROVIDER_ID)
    assert provider is not None and provider.context_resolver is not None

    coll = Collection(
        slug="alpine-survey",
        name="Alpine Survey",
        owner_id="secret-owner@example.com",
        image_count=7,
    )
    db.add(coll)
    await db.flush()

    viewer = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW})).deps
    manager = _run_ctx(db, permissions=frozenset({constants.PERM_VIEW, constants.PERM_MANAGE})).deps
    unauth = _run_ctx(db, permissions=frozenset()).deps
    path = f"{constants.VIEW_PREFIX}/{coll.id}/review"

    assert await provider.context_resolver(viewer, path) is None
    resolved = await provider.context_resolver(manager, path)
    assert resolved is not None
    assert "Alpine Survey" in resolved and f"collection_id={coll.id}" in resolved
    assert "secret-owner@example.com" not in resolved
    assert await provider.context_resolver(unauth, path) is None
    assert await provider.context_resolver(manager, f"{constants.VIEW_PREFIX}/") is None
