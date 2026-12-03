"""AI-assisted SEO title and meta description suggestions for pages (#392).

``simple_module_ai`` is an optional extra: every import from ``sm_ai.contracts``
is deferred behind :func:`ai_installed` so pagebuilder boots and serves normally
when the AI module is absent.
"""

from __future__ import annotations

import html
import importlib.util
import re
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import Depends, HTTPException

from pagebuilder.core import locales

SeoField = Literal["meta_title", "meta_description"]

#: Hard column limits on ``pagebuilder_pages``.
FIELD_MAX_LENGTH: dict[SeoField, int] = {
    "meta_title": 200,
    "meta_description": 500,
}

#: Soft SEO length targets for the prompt.
_FIELD_GUIDANCE: dict[SeoField, str] = {
    "meta_title": (
        "Write one concise SEO meta title (aim for 40-60 characters, never exceed 200). "
        "Return plain text only: no quotes, no markdown, no prefixes or explanations."
    ),
    "meta_description": (
        "Write one concise SEO meta description (aim for 120-160 characters, never exceed 500). "
        "Return plain text only: no quotes, no markdown, no prefixes or explanations."
    ),
}

_MAX_BODY_CHARS = 12_000

#: Prose keys in Puck block props and nested item dicts.
#: Layout/enum/URL/style keys (e.g. ``gap``, ``align``, ``columns``, ``variant``,
#: ``size``, ``href``, ``src``, ``id``) are deliberately excluded so layout-only
#: blocks never bypass the empty-body check, while nested lists/dicts under ANY
#: key (such as ``columns[].content``, ``grid``, ``row``, ``container``, ``items``)
#: are always traversed recursively.
_PROSE_KEYS: frozenset[str] = frozenset(
    {
        "afterLabel", "alt", "answer", "attribution", "author", "beforeLabel", "bio", "body",
        "bulletList", "buttonLabel", "buttonText", "caption", "cardLinkLabel", "category",
        "content", "credit", "ctaLabel", "ctaText", "datePill", "description", "enquiryOptions",
        "excerpt", "eyebrow", "footnote", "greeting", "headers", "heading", "html", "iconAlt",
        "image1Alt", "image2Alt", "imageAlt", "imageTag", "intro", "items", "kicker", "label",
        "lead", "linkLabel", "logoAlt", "markdown", "message", "meta", "name", "note",
        "primaryLabel", "privacyText", "question", "quote", "richText", "rich_text", "role",
        "rows", "secondaryLabel", "series", "signature", "source", "subheading", "subtext",
        "subtitle", "successBody", "successTitle", "summary", "tag", "tagline", "termsLabel",
        "text", "title", "value", "viewAllLabel",
    }
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WS_RE = re.compile(r"\s+")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_URL_LIKE_RE = re.compile(r"^(?:https?://|mailto:|tel:|data:|/media/|/p/|/static/)", re.IGNORECASE)
_PUCK_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*-[0-9a-f]{8}-[0-9a-f-]{12,}$")

_AI_ERROR_STATUS: dict[str, int] = {
    "ai_not_configured": 503,
    "quota_exceeded": 402,
    "invalid_output": 502,
    "ai_error": 502,
}


def ai_installed() -> bool:
    """Whether the optional ``simple_module_ai`` package is installed."""
    return importlib.util.find_spec("sm_ai") is not None


async def _no_ai_charge() -> None:
    return None


def ai_request_dependency() -> Any:
    """FastAPI dependency that meters an AI request when ``sm_ai`` is installed."""
    if not ai_installed():
        return Depends(_no_ai_charge)
    from sm_ai.contracts import RequiresAiRequest

    return RequiresAiRequest()


def _clean_fragment(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    if _URL_LIKE_RE.match(text) or _HEX_COLOR_RE.match(text) or _PUCK_ID_RE.match(text):
        return ""
    if "<" in text and ">" in text:
        text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", _CONTROL_RE.sub(" ", text)).strip()


def _walk_prose(value: object, *, key: str | None = None) -> Iterator[str]:
    if isinstance(value, str):
        if key in _PROSE_KEYS:
            cleaned = _clean_fragment(value)
            if cleaned:
                yield cleaned
    elif isinstance(value, list):
        for item in value:
            yield from _walk_prose(item, key=key)
    elif isinstance(value, dict):
        for child_key, item in value.items():
            yield from _walk_prose(item, key=child_key)


def extract_draft_prose(draft_data: dict[str, Any] | None) -> str:
    """Extract plain prose text from a Puck draft document."""
    if not isinstance(draft_data, dict):
        return ""
    parts: list[str] = []
    total = 0
    for section_key in ("content", "zones"):
        section = draft_data.get(section_key)
        if section is None:
            continue
        for fragment in _walk_prose(section):
            parts.append(fragment)
            total += len(fragment) + 1
            if total >= _MAX_BODY_CHARS:
                break
        if total >= _MAX_BODY_CHARS:
            break
    joined = "\n".join(parts)
    return joined[:_MAX_BODY_CHARS].strip()


def sanitize_suggestion(raw: str, max_length: int) -> str:
    """Collapse control characters/newlines into a single line and clamp length."""
    cleaned = _WS_RE.sub(" ", _CONTROL_RE.sub(" ", raw)).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'", "«", "„"}:
        cleaned = cleaned[1:-1].strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip()
    return cleaned


def resolve_content_locale(raw_locale: str | None) -> str:
    """Resolve and validate the content locale against configured pagebuilder locales."""
    if raw_locale is None or not raw_locale.strip():
        return locales.default()
    resolved = locales.resolve(raw_locale)
    if resolved is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{raw_locale!r} is not a content locale. "
                f"Configured: {', '.join(locales.supported())}."
            ),
        )
    return resolved


def _build_prompt(*, field: SeoField, body_text: str, title: str | None, locale: str) -> str:
    lines = [
        f"You are an editorial SEO assistant. Write your response in language code '{locale}'.",
        _FIELD_GUIDANCE[field],
        "Base your suggestion strictly on the draft content below.",
    ]
    clean_title = _clean_fragment(title) if title else ""
    if clean_title:
        lines.append(f"Current page title: {clean_title}")
    lines.append("Draft body:")
    lines.append(body_text)
    return "\n\n".join(lines)


async def suggest_seo(
    *,
    field: SeoField,
    draft_data: dict[str, Any] | None,
    title: str | None,
    locale: str,
    charge: object,
) -> tuple[str, str]:
    """Generate one SEO suggestion from the draft body without saving anything."""
    body_text = extract_draft_prose(draft_data)
    if not body_text:
        raise HTTPException(
            status_code=422,
            detail="Draft body is empty. Add content to the page before requesting a suggestion.",
        )

    if not ai_installed():
        raise HTTPException(status_code=503, detail="ai_not_configured")

    from sm_ai.contracts import AiCallError, call

    prompt = _build_prompt(field=field, body_text=body_text, title=title, locale=locale)
    try:
        result = await call(
            prompt,
            str,
            tier="fast",
            source=f"pagebuilder:seo_{field}",
            request_charge=charge,
        )
    except AiCallError as exc:
        status_code = _AI_ERROR_STATUS.get(exc.code, 502)
        raise HTTPException(status_code=status_code, detail=exc.code) from exc

    suggestion = sanitize_suggestion(result.output, FIELD_MAX_LENGTH[field])
    if not suggestion:
        raise HTTPException(status_code=502, detail="invalid_output")
    return suggestion, result.model_name
