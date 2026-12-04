"""Optional ``simple_module_chat`` provider for Newsletter.

Registers read tools (gated by ``newsletter.view``) and a HITL-gated draft-campaign
creation tool (gated by ``newsletter.edit``) when ``simple_module_chat`` and
``simple_module_ai`` are installed. Exposes campaigns, block templates, and
aggregate delivery/open/click counts ONLY — never subscriber lists, email
addresses, recipient rows, or bounce logs.
"""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi import FastAPI
from sm_records.contracts.newsletter import CallerRoles
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.campaigns import drafts
from sm_newsletter.campaigns.access import readable_lists
from sm_newsletter.content.blocks import BLOCK_TYPES, dump_body, parse_body
from sm_newsletter.core import constants
from sm_newsletter.core.errors import NewsletterError
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign
from sm_newsletter.web.schemas.campaigns import CampaignCreate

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

PROVIDER_ID = "newsletter"
PROVIDER_TITLE = "Newsletter"
_MAX_BODY_CHARS = 3_000
_MAX_LIMIT = 50
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TYPE_PERM_PREFIX = "records.type."

_INSTRUCTIONS = (
    "You can inspect Newsletter campaigns, available email block templates, and "
    "aggregate delivery/open/click counts, and propose new DRAFT campaigns. "
    "You can never send, schedule, or delete campaigns, and you have no access "
    "to subscriber lists, subscriber email addresses, or recipient logs. "
    "Always include the clickable admin_url when referring to a specific campaign."
)


_WILDCARD_PERMS = frozenset({"*", "records.*", "records.type.*"})


def _require_ctx(ctx: RunContext[ChatContext]) -> tuple[AsyncSession, str, CallerRoles]:
    ai_ctx = ctx.deps.ai_context
    if ai_ctx.session is None:
        raise RuntimeError("Newsletter chat tools require an active database session.")
    if not ai_ctx.tenant_id:
        raise RuntimeError("Newsletter chat tools require a bound tenant_id.")
    if "admin" in ai_ctx.roles or any(p in _WILDCARD_PERMS for p in ai_ctx.permissions):
        return ai_ctx.session, ai_ctx.tenant_id, CallerRoles(list(ai_ctx.roles))
    granted = [
        p[len(_TYPE_PERM_PREFIX) :]
        for p in ai_ctx.permissions
        if p.startswith(_TYPE_PERM_PREFIX) and len(p) > len(_TYPE_PERM_PREFIX)
    ]
    return ai_ctx.session, ai_ctx.tenant_id, CallerRoles(list(ai_ctx.roles), granted=granted)


def _clamp_limit(limit: int, default: int) -> int:
    return default if limit <= 0 else min(limit, _MAX_LIMIT)


def _campaign_admin_url(campaign_id: int | None) -> str:
    return f"{constants.VIEW_PREFIX}/campaigns/{campaign_id}"


def _serialize_campaign(campaign: Campaign) -> dict[str, Any]:
    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "subject": campaign.subject,
        "preheader": campaign.preheader,
        "status": campaign.status,
        "updated_at": campaign.updated_at.isoformat() if campaign.updated_at else None,
        "admin_url": _campaign_admin_url(campaign.id),
    }


def _extract_plain_body(blocks: list[Any] | None) -> str:
    if not blocks:
        return ""
    parts: list[str] = []
    for item in blocks:
        if not isinstance(item, dict) or not isinstance(item.get("props"), dict):
            continue
        kind, props = str(item.get("type") or ""), item["props"]
        if kind == "Heading":
            raw = str(props.get("text") or "").strip()
        elif kind == "RichText":
            stripped = _HTML_TAG_RE.sub(" ", str(props.get("html") or ""))
            raw = _WS_RE.sub(" ", html.unescape(stripped)).strip()
        elif kind == "Button":
            raw = str(props.get("label") or "").strip()
        elif kind in ("ArticleCard", "PageCard", "EventCard"):
            vals = [v for k in ("title", "excerpt") if (v := str(props.get(k) or "").strip())]
            raw = " — ".join(vals)
        else:
            raw = ""
        if raw:
            parts.append(raw)
    return "\n".join(parts)[:_MAX_BODY_CHARS].strip()


def _body_from_text(body_text: str) -> list[dict[str, Any]]:
    cleaned = body_text.strip()
    if not cleaned:
        return []
    chunks = [c.strip() for c in re.split(r"\n{2,}", cleaned) if c.strip()]
    if not chunks:
        return []
    body_html = "".join(f"<p>{html.escape(c)}</p>" for c in chunks)
    raw = [{"type": "RichText", "props": {"id": f"rt-{uuid4().hex[:12]}", "html": body_html}}]
    return dump_body(parse_body(raw))


def build_chat_provider() -> ChatProvider:
    """Build the Newsletter ``ChatProvider`` descriptor."""
    from pydantic_ai.toolsets import FunctionToolset
    from sm_ai.contracts import ToolPolicy
    from sm_chat.contracts import ChatSuggestedPrompt

    toolset: FunctionToolset[ChatContext] = FunctionToolset(sequential=True)

    @toolset.tool
    async def list_campaigns(
        ctx: RunContext[ChatContext], status: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        """List Newsletter campaigns visible to the caller, optionally filtered by status."""
        db, tenant_id, roles = _require_ctx(ctx)
        clean_status = status.strip().lower() if status and status.strip() else None
        if clean_status is not None and clean_status not in constants.CAMPAIGN_STATUSES:
            valid = ", ".join(constants.CAMPAIGN_STATUSES)
            raise ValueError(f"Invalid campaign status {status!r}. Valid values: {valid}.")
        with tenant_scope(tenant_id):
            items, _ = await drafts.list_campaigns(
                db,
                tenant_id=tenant_id,
                roles=roles,
                status=clean_status,
                q=None,
                offset=0,
                limit=_clamp_limit(limit, 20),
            )
        return [_serialize_campaign(c) for c in items]

    @toolset.tool
    async def get_campaign(ctx: RunContext[ChatContext], campaign_id: str) -> dict[str, Any]:
        """Return campaign metadata, body summary, and aggregate delivery/open/click counts."""
        db, tenant_id, roles = _require_ctx(ctx)
        try:
            cid = int(campaign_id)
        except ValueError:
            return {"error": f"Invalid campaign_id: {campaign_id!r}"}
        with tenant_scope(tenant_id):
            try:
                campaign = await drafts.get_campaign(
                    db, tenant_id=tenant_id, campaign_id=cid, roles=roles
                )
            except NewsletterError:
                return {"error": "Campaign not found"}
        return {
            **_serialize_campaign(campaign),
            "body_summary": _extract_plain_body(campaign.body),
            "metrics": {
                "recipient_count": campaign.recipient_count,
                "sent_count": campaign.sent_count,
                "failed_count": campaign.failed_count,
                "bounced_count": campaign.bounced_count,
                "suppressed_count": campaign.suppressed_count,
                "open_unique_count": campaign.open_unique_count,
                "open_total_count": campaign.open_total_count,
                "click_unique_count": campaign.click_unique_count,
                "click_total_count": campaign.click_total_count,
                "unsubscribe_count": campaign.unsubscribe_count,
            },
        }

    @toolset.tool
    async def list_templates(ctx: RunContext[ChatContext], limit: int = 20) -> list[dict[str, Any]]:
        """List available Newsletter content block templates."""
        _require_ctx(ctx)
        return [
            {"id": block_type.lower(), "name": block_type, "updated_at": None}
            for block_type in BLOCK_TYPES[: _clamp_limit(limit, 20)]
        ]

    @toolset.tool
    async def create_draft_campaign(
        ctx: RunContext[ChatContext],
        name: str,
        subject: str,
        preheader: str = "",
        body_text: str = "",
        list_type_key: str | None = None,
    ) -> dict[str, Any]:
        """Create a new DRAFT Newsletter campaign (never sent or scheduled)."""
        db, tenant_id, roles = _require_ctx(ctx)
        with tenant_scope(tenant_id):
            target = list_type_key.strip() if list_type_key and list_type_key.strip() else ""
            if not target:
                available = await readable_lists(db, tenant_id=tenant_id, roles=roles)
                if not available:
                    return {"error": "No readable subscription list is configured."}
                target = available[0]
            payload = CampaignCreate(
                name=name.strip(),
                list_type_key=target,
                subject=subject.strip(),
                preheader=preheader.strip(),
            )
            campaign = await drafts.create_draft(db, tenant_id=tenant_id, data=payload, roles=roles)
            blocks = _body_from_text(body_text)
            if blocks:
                campaign.body = blocks
                db.add(campaign)
                await db.flush()
                await db.refresh(campaign)
        return {
            "id": str(campaign.id),
            "name": campaign.name,
            "subject": campaign.subject,
            "preheader": campaign.preheader,
            "status": "draft",
            "admin_url": _campaign_admin_url(campaign.id),
        }

    read_policy = ToolPolicy(permissions=(constants.PERM_VIEW,))
    draft_policy = ToolPolicy(
        permissions=(constants.PERM_EDIT,),
        requires_approval=True,
        approval_metadata={"module": PROVIDER_ID, "action": "create_draft_campaign"},
    )
    return ChatProvider(
        id=PROVIDER_ID,
        title=PROVIDER_TITLE,
        instructions=_INSTRUCTIONS,
        toolset=toolset,
        policies={
            "list_campaigns": read_policy,
            "get_campaign": read_policy,
            "list_templates": read_policy,
            "create_draft_campaign": draft_policy,
        },
        suggested_prompts=(
            ChatSuggestedPrompt(
                id="newsletter.list_campaigns",
                label="List recent newsletter campaigns and their status",
                prompt="List our recent newsletter campaigns and their current status.",
                required_permissions=(constants.PERM_VIEW,),
            ),
            ChatSuggestedPrompt(
                id="newsletter.draft_campaign",
                label="Draft a newsletter campaign",
                prompt="Help me draft a new newsletter campaign.",
                required_permissions=(constants.PERM_VIEW,),
            ),
        ),
    )


def register_chat_provider_if_installed(app: FastAPI) -> None:
    """Register the Newsletter chat provider when ``simple_module_chat`` is installed."""
    try:
        from sm_ai.contracts import ToolPolicy as _ToolPolicy  # noqa: F401
        from sm_chat.contracts import register_chat_provider
    except ImportError:
        return
    register_chat_provider(app, build_chat_provider(), replace=True)
