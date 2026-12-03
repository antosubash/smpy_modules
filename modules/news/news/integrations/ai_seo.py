"""AI-assisted SEO title, meta description, and excerpt suggestions for news (#392).

``simple_module_ai`` is an optional extra: every import from ``sm_ai.contracts``
is deferred behind :func:`ai_installed` so news boots and serves normally when
the AI module is absent.
"""

from __future__ import annotations

import html
import importlib.util
import re
from collections.abc import Iterator
from typing import Any, Literal

from fastapi import Depends, HTTPException

from news.core import locales
from news.core.constants import MAX_TITLE_LEN, MAX_URL_LEN

NewsSeoField = Literal["seo_title", "meta_description", "excerpt"]

#: Hard column limits on ``news_articles`` (title=200, meta_description=500).
FIELD_MAX_LENGTH: dict[NewsSeoField, int] = {
    "seo_title": MAX_TITLE_LEN,
    "meta_description": MAX_URL_LEN,
    "excerpt": MAX_URL_LEN,
}

#: Field-specific prompt guidance.
_FIELD_GUIDANCE: dict[NewsSeoField, str] = {
    "seo_title": (
        "Write one concise SEO headline / title for this article (aim for 45-65 characters, "
        f"never exceed {MAX_TITLE_LEN}). Return plain text only: no quotes, no markdown, "
        "no prefixes or explanations."
    ),
    "meta_description": (
        "Write one concise SEO meta description for this article (aim for 120-160 characters, "
        f"never exceed {MAX_URL_LEN}). Return plain text only: no quotes, no markdown, "
        "no prefixes or explanations."
    ),
    "excerpt": (
        "Write a concise 1-2 sentence editorial summary / excerpt for this article suitable for "
        f"both archive cards and search snippets (aim for 120-200 characters, never exceed "
        f"{MAX_URL_LEN}). Return plain text only: no quotes, no markdown, no prefixes "
        "or explanations."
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
    """Extract plain prose text from an article's Puck draft document."""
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


def resolve_article_locale(raw_locale: str | None) -> str:
    """Return a validated content locale tag for the prompt."""
    if raw_locale is None or not raw_locale.strip():
        return locales.default()
    resolved = locales.resolve(raw_locale)
    if resolved is not None:
        return resolved
    # An article row may predate a locale removal; keep a safe tag if well-formed.
    cleaned = raw_locale.strip().lower()
    if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", cleaned):
        return cleaned
    return locales.default()


def _build_prompt(*, field: NewsSeoField, body_text: str, title: str | None, locale: str) -> str:
    lines = [
        f"You are an editorial assistant. Write your response in language code '{locale}'.",
        _FIELD_GUIDANCE[field],
        "Base your suggestion strictly on the draft article body below.",
    ]
    clean_title = _clean_fragment(title) if title else ""
    if clean_title:
        lines.append(f"Current headline: {clean_title}")
    lines.append("Draft article body:")
    lines.append(body_text)
    return "\n\n".join(lines)


async def suggest_article_seo(
    *,
    field: NewsSeoField,
    draft_data: dict[str, Any] | None,
    title: str | None,
    locale: str,
    charge: object,
) -> tuple[str, str]:
    """Generate one SEO title, meta description, or excerpt suggestion without saving."""
    body_text = extract_draft_prose(draft_data)
    if not body_text:
        raise HTTPException(
            status_code=422,
            detail=(
                "Draft body is empty. Add content to the article before requesting a suggestion."
            ),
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
            source=f"news:seo_{field}",
            request_charge=charge,
        )
    except AiCallError as exc:
        status_code = _AI_ERROR_STATUS.get(exc.code, 502)
        raise HTTPException(status_code=status_code, detail=exc.code) from exc

    suggestion = sanitize_suggestion(result.output, FIELD_MAX_LENGTH[field])
    if not suggestion:
        raise HTTPException(status_code=502, detail="invalid_output")
    return suggestion, result.model_name
