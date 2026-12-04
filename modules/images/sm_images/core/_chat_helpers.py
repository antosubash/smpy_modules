"""Shared helpers and active-screen context resolver for Images chat provider."""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from sqlmodel import col, select

from sm_images.core import constants
from sm_images.core.access import POLICY
from sm_images.core.tenancy import tenant_scope
from sm_images.models.collection import Collection
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.models.image import Image
from sm_images.models.prompt import PromptResult

if TYPE_CHECKING:
    from sm_ai.contracts import AiRequestContext
    from sm_chat.contracts import ChatContext

_COLLECTION_PATH_RE = re.compile(
    rf"^{re.escape(constants.VIEW_PREFIX)}/([0-9a-fA-F-]{{36}})(?:/review)?/?$"
)


def extract_caption(result: PromptResult | None) -> str | None:
    """Return the reviewed or generated caption string, if present."""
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


def effective_status(image: Image, caption_result: PromptResult | None) -> str:
    """Compute a concise status label for an image and its caption step."""
    if caption_result is not None:
        if caption_result.status == StepStatus.COMPLETED:
            return caption_result.review_status.value
        return caption_result.status.value
    if image.processed_generation >= image.processing_generation:
        return "processed"
    return "processing"


def parse_uuid(raw: str) -> uuid.UUID | None:
    """Parse a UUID string, returning ``None`` on invalid input."""
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def principal_for_ai(ai: AiRequestContext) -> ResourcePrincipal:
    """Build an Images ``ResourcePrincipal`` from ``AiRequestContext``."""
    return ResourcePrincipal(
        user_id=ai.user_id or None,
        roles=ai.roles,
        permissions=ai.permissions,
        tenant_id=ai.tenant_id,
    )


async def resolve_collection_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    """Resolve active-screen context when viewing an Images collection."""
    from sm_ai.contracts import ToolPolicy

    match = _COLLECTION_PATH_RE.match(urlsplit(current_path).path)
    if match is None:
        return None
    cid = parse_uuid(match.group(1))
    if cid is None:
        return None
    ai_ctx = chat_ctx.ai_context
    if ai_ctx.session is None or not ToolPolicy(permissions=(constants.PERM_VIEW,)).is_allowed(
        ai_ctx
    ):
        return None
    principal = principal_for_ai(ai_ctx)
    stmt = POLICY.filter(
        principal,
        ACTION_VIEW,
        select(Collection).where(
            col(Collection.id) == cid,
            col(Collection.is_deleted).is_(False),
        ),
    )
    with tenant_scope(ai_ctx.tenant_id):
        collection = (await ai_ctx.session.execute(stmt)).scalars().first()
    if collection is None:
        return None
    return (
        f"The user is currently viewing Images collection {collection.name!r} "
        f"(collection_id={collection.id}, slug={collection.slug!r}, "
        f"image_count={collection.image_count})."
    )
