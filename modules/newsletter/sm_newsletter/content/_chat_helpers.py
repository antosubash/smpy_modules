"""Shared helpers and active-screen context resolver for Newsletter chat provider."""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import uuid4

from sm_records.contracts.newsletter import CallerRoles

from sm_newsletter.campaigns import drafts
from sm_newsletter.content.blocks import dump_body, parse_body
from sm_newsletter.core import constants
from sm_newsletter.core.errors import NewsletterError
from sm_newsletter.core.tenancy import tenant_scope

if TYPE_CHECKING:
    from sm_ai.contracts import AiRequestContext
    from sm_chat.contracts import ChatContext

_MAX_BODY_CHARS = 3_000
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TYPE_PERM_PREFIX = "records.type."
_WILDCARD_PERMS = frozenset({"*", "records.*", "records.type.*"})
_CAMPAIGN_PATH_RE = re.compile(
    rf"^{re.escape(constants.VIEW_PREFIX)}/campaigns/(\d+)(?:/(?:report|edit))?/?$"
)


def caller_roles_for(ai_ctx: AiRequestContext) -> CallerRoles:
    """Build ``CallerRoles`` from ``AiRequestContext`` with wildcard parity."""
    if "admin" in ai_ctx.roles or any(p in _WILDCARD_PERMS for p in ai_ctx.permissions):
        return CallerRoles(list(ai_ctx.roles))
    granted = [
        p[len(_TYPE_PERM_PREFIX) :]
        for p in ai_ctx.permissions
        if p.startswith(_TYPE_PERM_PREFIX) and len(p) > len(_TYPE_PERM_PREFIX)
    ]
    return CallerRoles(list(ai_ctx.roles), granted=granted)


def extract_plain_body(blocks: list[Any] | None) -> str:
    """Extract bounded plain text from Newsletter body blocks."""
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


def body_from_text(body_text: str) -> list[dict[str, Any]]:
    """Convert plain paragraph text into validated Newsletter RichText blocks."""
    cleaned = body_text.strip()
    if not cleaned:
        return []
    chunks = [c.strip() for c in re.split(r"\n{2,}", cleaned) if c.strip()]
    if not chunks:
        return []
    body_html = "".join(f"<p>{html.escape(c)}</p>" for c in chunks)
    raw = [{"type": "RichText", "props": {"id": f"rt-{uuid4().hex[:12]}", "html": body_html}}]
    return dump_body(parse_body(raw))


async def resolve_campaign_context(chat_ctx: ChatContext, current_path: str) -> str | None:
    """Resolve active-screen context when viewing or editing a Newsletter campaign."""
    from sm_ai.contracts import ToolPolicy

    match = _CAMPAIGN_PATH_RE.match(urlsplit(current_path).path)
    if match is None:
        return None
    ai_ctx = chat_ctx.ai_context
    if (
        ai_ctx.session is None
        or not ai_ctx.tenant_id
        or not ToolPolicy(permissions=(constants.PERM_VIEW,)).is_allowed(ai_ctx)
    ):
        return None
    roles = caller_roles_for(ai_ctx)
    with tenant_scope(ai_ctx.tenant_id):
        try:
            campaign = await drafts.get_campaign(
                ai_ctx.session,
                tenant_id=ai_ctx.tenant_id,
                campaign_id=int(match.group(1)),
                roles=roles,
            )
        except NewsletterError:
            return None
    return (
        f"The user is currently viewing Newsletter campaign #{campaign.id} "
        f"(campaign_id={campaign.id}, name={campaign.name!r}, "
        f"subject={campaign.subject!r}, status={campaign.status})."
    )
