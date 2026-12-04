"""Optional ``simple_module_chat`` provider for Images.

Registers read-only tools (gated by ``images.view``) for inspecting collections,
caption coverage, and safe image metadata. Never exposes original asset URLs,
storage keys, or uploader/owner PII.
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_images.core import constants
from sm_images.core.access import POLICY
from sm_images.core.tenancy import tenant_scope
from sm_images.models.collection import Collection
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.models.image import Image
from sm_images.models.prompt import PromptResult
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID

if TYPE_CHECKING:
    from pydantic_ai import RunContext
    from sm_chat.contracts import ChatContext, ChatProvider
else:
    try:
        from pydantic_ai import RunContext
        from sm_chat.contracts import ChatContext, ChatProvider
    except ImportError:  # pragma: no cover - optional [chat] extra absent
        RunContext = Any
        ChatContext = Any
        ChatProvider = Any

PROVIDER_ID = "images"
PROVIDER_TITLE = "Images"
_MAX_LIMIT = 50
_SEARCH_SCAN_LIMIT = 500

_INSTRUCTIONS = (
    "You can inspect Images collections, caption coverage summaries, and safe image metadata. "
    "All Images tools are read-only. Never expose raw original file URLs or uploader info. "
    "Always include the clickable admin_url when referring to a collection or image."
)


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("Images chat tools require an active database session.")
    return session


def _clamp_limit(limit: int, default: int) -> int:
    if limit <= 0:
        return default
    return min(limit, _MAX_LIMIT)


def _collection_admin_url(collection_id: uuid.UUID) -> str:
    return f"{constants.VIEW_PREFIX}/{collection_id}"


def _image_admin_url(image_id: uuid.UUID) -> str:
    return f"{constants.VIEW_PREFIX}/images/{image_id}"


def _extract_caption(result: PromptResult | None) -> str | None:
    if result is None:
        return None
    if result.review_status in (ReviewStatus.ACCEPTED, ReviewStatus.CORRECTED) and isinstance(
        result.reviewed_data, dict
    ):
        text = result.reviewed_data.get("caption")
        if isinstance(text, str) and text.strip():
            return text.strip()
    if isinstance(result.result_data, dict):
        text = result.result_data.get("caption")
        if isinstance(text, str) and text.strip():
            return text.strip()
    if isinstance(result.result_text, str) and result.result_text.strip():
        return result.result_text.strip()
    return None


def _effective_status(image: Image, caption_result: PromptResult | None) -> str:
    if caption_result is not None:
        if caption_result.status == StepStatus.COMPLETED:
            return caption_result.review_status.value
        return caption_result.status.value
    if image.processed_generation >= image.processing_generation:
        return "processed"
    return "processing"


def _parse_uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def _principal_for(ctx: RunContext[ChatContext]) -> ResourcePrincipal:
    ai = ctx.deps.ai_context
    return ResourcePrincipal(
        user_id=ai.user_id or None,
        roles=ai.roles,
        permissions=ai.permissions,
        tenant_id=ai.tenant_id,
    )


def build_chat_provider() -> ChatProvider:
    """Build the Images ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_collections(
        ctx: RunContext[ChatContext],
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List image collections visible to the requesting user in the current tenant."""
        db = _require_session(ctx)
        clamped = _clamp_limit(limit, 20)
        stmt = POLICY.filter(
            _principal_for(ctx),
            ACTION_VIEW,
            select(Collection).where(col(Collection.is_deleted).is_(False)).order_by(col(Collection.created_at).desc()).limit(clamped),
        )
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            rows = list((await db.execute(stmt)).scalars().all())
        return [
            {
                "id": str(item.id),
                "name": item.name,
                "slug": item.slug,
                "image_count": item.image_count,
                "admin_url": _collection_admin_url(item.id),
            }
            for item in rows
        ]

    @toolset.tool
    async def get_collection_summary(
        ctx: RunContext[ChatContext],
        collection_id: str,
    ) -> dict[str, Any]:
        """Return aggregate status counts and caption coverage for an image collection."""
        db = _require_session(ctx)
        cid = _parse_uuid(collection_id)
        if cid is None:
            return {"error": f"Invalid collection_id: {collection_id!r}"}
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            base = select(Collection).where(
                col(Collection.id) == cid, col(Collection.is_deleted).is_(False)
            )
            coll_stmt = POLICY.filter(_principal_for(ctx), ACTION_VIEW, base)
            collection = (await db.execute(coll_stmt)).scalars().first()
            if collection is None:
                return {"error": "Collection not found"}

            img_stmt = (
                select(Image, PromptResult)
                .outerjoin(
                    PromptResult,
                    (col(PromptResult.image_id) == col(Image.id))
                    & (col(PromptResult.step) == CAPTION_STEP_ID),
                )
                .where(
                    col(Image.collection_id) == cid,
                    col(Image.is_deleted).is_(False),
                )
            )
            rows = list((await db.execute(img_stmt)).all())

        total = len(rows)
        captioned = 0
        status_counts: Counter[str] = Counter()
        for image, caption_result in rows:
            caption_text = _extract_caption(caption_result)
            if (
                caption_result is not None
                and caption_result.status == StepStatus.COMPLETED
                and caption_text is not None
            ):
                captioned += 1
            status_counts[_effective_status(image, caption_result)] += 1

        return {
            "id": str(collection.id),
            "name": collection.name,
            "slug": collection.slug,
            "total": total,
            "captioned": captioned,
            "missing_caption": total - captioned,
            "by_status": dict(sorted(status_counts.items())),
            "admin_url": _collection_admin_url(collection.id),
        }

    @toolset.tool
    async def search_images(
        ctx: RunContext[ChatContext],
        collection_id: str | None = None,
        query: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search images by filename or caption without exposing original URLs or uploader PII."""
        db = _require_session(ctx)
        clamped = _clamp_limit(limit, 20)
        cid: uuid.UUID | None = None
        if collection_id is not None and collection_id.strip():
            cid = _parse_uuid(collection_id)
            if cid is None:
                return []

        needle = query.strip().lower()
        stmt = POLICY.filter(
            _principal_for(ctx),
            ACTION_VIEW,
            select(Image, PromptResult)
            .join(Collection, col(Collection.id) == col(Image.collection_id))
            .outerjoin(
                PromptResult,
                (col(PromptResult.image_id) == col(Image.id))
                & (col(PromptResult.step) == CAPTION_STEP_ID),
            )
            .where(
                col(Collection.is_deleted).is_(False),
                col(Image.is_deleted).is_(False),
            )
            .order_by(col(Image.created_at).desc())
            .limit(_SEARCH_SCAN_LIMIT if needle else clamped),
        )
        if cid is not None:
            stmt = stmt.where(col(Image.collection_id) == cid)

        with tenant_scope(ctx.deps.ai_context.tenant_id):
            rows = list((await db.execute(stmt)).all())

        results: list[dict[str, Any]] = []
        for image, caption_result in rows:
            caption_text = _extract_caption(caption_result)
            if needle:
                haystack = f"{image.filename} {caption_text or ''}".lower()
                if needle not in haystack:
                    continue
            results.append(
                {
                    "id": str(image.id),
                    "collection_id": str(image.collection_id),
                    "filename": image.filename,
                    "caption": caption_text,
                    "status": _effective_status(image, caption_result),
                    "admin_url": _image_admin_url(image.id),
                }
            )
            if len(results) >= clamped:
                break
        return results

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_collections": read_policy,
            "get_collection_summary": read_policy,
            "search_images": read_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="images.collections_coverage",
                label="Show image collections and caption coverage",
                prompt="Show our image collections and summarize their caption coverage.",
                required_permissions=(constants.PERM_VIEW,),
            ),
        ),
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Images chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
