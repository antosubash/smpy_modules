"""Optional ``simple_module_chat`` provider for PageBuilder.

Registers read tools and a HITL-gated draft-page creation tool when both
``simple_module_chat`` and ``simple_module_ai`` are installed. Never publishes,
deletes, or modifies published pages.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from pagebuilder.content.ai_seo import extract_draft_prose
from pagebuilder.content.service.pages import PagesService
from pagebuilder.contracts.schemas import PageCreate
from pagebuilder.core.permissions import PERM_EDIT
from pagebuilder.core.tenancy import tenant_scope
from pagebuilder.models import MediaAsset, Page, PageStatus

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

PROVIDER_ID = "pagebuilder"
PROVIDER_TITLE = "PageBuilder"
_MAX_PROSE_CHARS = 3_000
_MAX_LIMIT = 50
_EDIT_PATH_RE = re.compile(r"^/pagebuilder/(\d+)/edit(?:/|$)")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_INSTRUCTIONS = (
    "You can inspect PageBuilder pages and media assets, and propose new draft pages. "
    "You can never publish, delete, or edit published pages. "
    "Always include the clickable admin_url when referring to a specific page or media asset."
)


def _require_session(ctx: RunContext[ChatContext]) -> AsyncSession:
    session = ctx.deps.ai_context.session
    if session is None:
        raise RuntimeError("PageBuilder chat tools require an active database session.")
    return session


def _clamp_limit(limit: int, default: int) -> int:
    return default if limit <= 0 else min(limit, _MAX_LIMIT)


def _page_admin_url(page_id: int | None) -> str:
    return f"/pagebuilder/{page_id}/edit"


def _serialize_page_summary(page: Page) -> dict[str, Any]:
    return {
        "id": str(page.id),
        "title": page.title,
        "slug": page.slug,
        "locale": page.locale,
        "status": page.status.value,
        "updated_at": page.updated_at.isoformat() if page.updated_at else None,
        "admin_url": _page_admin_url(page.id),
    }


def _slugify(value: str) -> str:
    slug = _SLUG_NON_ALNUM_RE.sub("-", value.lower()).strip("-")[:200].rstrip("-")
    return slug or "draft-page"


def _parse_status(status: str | None) -> PageStatus | None:
    if status is None or not status.strip():
        return None
    try:
        return PageStatus(status.strip().lower())
    except ValueError as exc:
        valid = ", ".join(s.value for s in PageStatus)
        raise ValueError(f"Invalid page status {status!r}. Valid values: {valid}.") from exc


def _build_draft_document(title: str, intro_text: str) -> dict[str, Any]:
    cleaned_intro = intro_text.strip()
    content: list[dict[str, Any]] = []
    if cleaned_intro:
        content.append({"type": "Text", "props": {"id": f"Text-{uuid4()}", "text": cleaned_intro}})
    return {"root": {"props": {"title": title}}, "content": content, "zones": {}}


async def _resolve_page_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    from sm_ai.contracts import ToolPolicy

    match = _EDIT_PATH_RE.match(current_path)
    if match is None:
        return None
    ai_ctx = chat_ctx.ai_context
    if ai_ctx.session is None or not ToolPolicy(permissions=(PERM_EDIT,)).is_allowed(ai_ctx):
        return None
    with tenant_scope(ai_ctx.tenant_id):
        try:
            page = await PagesService(ai_ctx.session).get_page(int(match.group(1)))
        except HTTPException:
            return None
    return (
        f"The user is currently viewing PageBuilder page #{page.id} "
        f"({page.title!r}, slug={page.slug!r}, locale={page.locale!r}, "
        f"status={page.status.value})."
    )


def build_chat_provider() -> ChatProvider:
    """Build the PageBuilder ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_pages(
        ctx: RunContext[ChatContext],
        status: str | None = None,
        locale: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List PageBuilder pages filtered by optional status and locale."""
        db = _require_session(ctx)
        parsed_status = _parse_status(status)
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            pages, _ = await PagesService(db).list_pages(
                status=parsed_status,
                locale=locale.strip() if locale and locale.strip() else None,
                limit=_clamp_limit(limit, 20),
            )
        return [_serialize_page_summary(page) for page in pages]

    @toolset.tool
    async def get_page(ctx: RunContext[ChatContext], page_id: str) -> dict[str, Any]:
        """Return metadata, SEO fields, translation siblings, and extracted prose for a page."""
        db = _require_session(ctx)
        try:
            pid = int(page_id)
        except ValueError:
            return {"error": f"Invalid page_id: {page_id!r}"}
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            service = PagesService(db)
            try:
                page = await service.get_page(pid)
            except HTTPException:
                return {"error": "Page not found"}
            siblings = await service.list_translations(page.translation_group)
        translations = [
            {
                "id": str(sibling.id),
                "locale": sibling.locale,
                "slug": sibling.slug,
                "status": sibling.status.value,
                "admin_url": _page_admin_url(sibling.id),
            }
            for sibling in siblings
            if sibling.id != page.id and sibling.deleted_at is None
        ]
        return {
            **_serialize_page_summary(page),
            "meta_title": page.meta_title,
            "meta_description": page.meta_description,
            "translations": translations,
            "prose_summary": extract_draft_prose(page.draft_data)[:_MAX_PROSE_CHARS].strip(),
        }

    @toolset.tool
    async def search_pages(
        ctx: RunContext[ChatContext],
        query: str,
        locale: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search PageBuilder pages by title or slug."""
        db = _require_session(ctx)
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            pages, _ = await PagesService(db).list_pages(
                search=query,
                locale=locale.strip() if locale and locale.strip() else None,
                limit=_clamp_limit(limit, 10),
            )
        return [_serialize_page_summary(page) for page in pages]

    @toolset.tool
    async def list_media(
        ctx: RunContext[ChatContext],
        missing_alt_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List PageBuilder media asset metadata, optionally filtered to missing alt text."""
        db = _require_session(ctx)
        stmt = select(MediaAsset).order_by(col(MediaAsset.id).desc()).limit(_clamp_limit(limit, 20))
        if missing_alt_only:
            stmt = stmt.where(func.trim(col(MediaAsset.alt_text)) == "")
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            rows = list((await db.execute(stmt)).scalars().all())
        return [
            {
                "id": str(asset.id),
                "filename": asset.original_filename or asset.filename,
                "alt_text": asset.alt_text,
                "content_type": asset.content_type,
                "created_at": asset.created_at.isoformat() if asset.created_at else None,
                "admin_url": f"/pagebuilder/media/{asset.id}",
            }
            for asset in rows
        ]

    @toolset.tool
    async def create_draft_page(
        ctx: RunContext[ChatContext],
        title: str,
        slug: str | None = None,
        locale: str = "en",
        intro_text: str = "",
    ) -> dict[str, Any]:
        """Create a new DRAFT PageBuilder page (never published)."""
        db = _require_session(ctx)
        clean_title = title.strip()
        payload = PageCreate(
            title=clean_title,
            slug=_slugify(slug) if slug and slug.strip() else _slugify(clean_title),
            locale=locale.strip() if locale and locale.strip() else None,
            draft_data=_build_draft_document(clean_title, intro_text),
        )
        with tenant_scope(ctx.deps.ai_context.tenant_id):
            page = await PagesService(db).create(payload)
        return {
            "id": str(page.id),
            "title": page.title,
            "slug": page.slug,
            "locale": page.locale,
            "status": PageStatus.DRAFT.value,
            "admin_url": _page_admin_url(page.id),
        }

    read_policy = ToolPolicy(permissions=(PERM_EDIT,))
    draft_policy = ToolPolicy(
        permissions=(PERM_EDIT,),
        requires_approval=True,
        approval_metadata={"module": PROVIDER_ID, "action": "create_draft_page"},
    )
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_pages": read_policy,
            "get_page": read_policy,
            "search_pages": read_policy,
            "list_media": read_policy,
            "create_draft_page": draft_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="pagebuilder.list_recent",
                label="List recent pages and their status",
                prompt="List our recent PageBuilder pages and their current status.",
                required_permissions=(PERM_EDIT,),
            ),
            ChatSuggestedPrompt(
                id="pagebuilder.missing_alt",
                label="Find media assets missing alt text",
                prompt="Find media assets in PageBuilder that are missing alt text.",
                required_permissions=(PERM_EDIT,),
            ),
        ),
        context_resolver=_resolve_page_context,
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the PageBuilder chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
