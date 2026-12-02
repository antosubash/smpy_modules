"""Prompt builders and output sanitisers for newsletter AI assistance.

Privacy invariant: prompts contain ONLY campaign content (or public article
titles and excerpts) — never subscriber data, email addresses, list names,
audiences or segments.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Sequence

from sm_newsletter.content import richtext
from sm_newsletter.content.blocks import Block
from sm_newsletter.content.integrations.hits import CardHit

_CONTROL_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})


def _strip_control_chars(value: str) -> str:
    return "".join(" " if unicodedata.category(ch) in _CONTROL_CATEGORIES else ch for ch in value)

MAX_PROMPT_BODY_CHARS = 8000
MAX_SUBJECT_CHARS = 300
MAX_PREHEADER_CHARS = 300
MAX_HEADING_CHARS = 200
MAX_INTRO_CHARS = 4000

_WHITESPACE = re.compile(r"\s+")
_MERGE_BRACES = re.compile(r"\{\{|\}\}")
_BLANK_LINES = re.compile(r"\n{2,}")


def sanitize_header_suggestion(value: str, *, max_length: int) -> str:
    """Single-line plain text safe for subject, preheader or heading fields."""
    cleaned = _strip_control_chars(value)
    cleaned = _MERGE_BRACES.sub("", cleaned)
    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    return cleaned[:max_length].strip()


def sanitize_intro_text(value: str) -> str:
    """Plain-text paragraphs safe to preview and convert into RichText HTML."""
    # Preserve paragraph breaks while stripping other control characters and merge tags.
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _MERGE_BRACES.sub("", normalized)
    lines = [_strip_control_chars(line).strip() for line in normalized.split("\n")]
    paragraphs: list[str] = []
    buf: list[str] = []
    for line in lines:
        if line:
            buf.append(_WHITESPACE.sub(" ", line))
        elif buf:
            paragraphs.append(" ".join(buf))
            buf = []
    if buf:
        paragraphs.append(" ".join(buf))
    return "\n\n".join(paragraphs)[:MAX_INTRO_CHARS].strip()


def intro_to_richtext_html(intro: str) -> str:
    """Convert plain-text paragraphs into cleaned RichText HTML."""
    cleaned = sanitize_intro_text(intro)
    if not cleaned:
        return ""
    parts = [f"<p>{html.escape(p)}</p>" for p in _BLANK_LINES.split(cleaned) if p.strip()]
    return richtext.clean("".join(parts))


def extract_body_text(blocks: Sequence[Block]) -> str:
    """Extract only textual campaign content from validated blocks.

    Never includes subscriber data, tracking metadata or raw HTML markup.
    """
    sections: list[str] = []
    for block in blocks:
        kind = block.type
        p = block.props
        if kind == "Heading":
            sections.append(p.text.strip())
        elif kind == "RichText":
            text = richtext.to_text(p.html).strip()
            if text:
                sections.append(text)
        elif kind in ("ArticleCard", "PageCard"):
            lines = [line.strip() for line in (p.title, p.excerpt) if line and line.strip()]
            if lines:
                sections.append("\n".join(lines))
        elif kind == "EventCard":
            parts = (p.title, p.place, p.excerpt)
            lines = [line.strip() for line in parts if line and line.strip()]
            if lines:
                sections.append("\n".join(lines))
        elif kind == "Button" and p.label.strip():
            sections.append(p.label.strip())
        elif kind == "Image" and p.alt.strip():
            sections.append(p.alt.strip())
    joined = "\n\n".join(s for s in sections if s)
    return joined[:MAX_PROMPT_BODY_CHARS].strip()


def build_subject_prompt(
    *, body_text: str, current_subject: str = "", current_preheader: str = ""
) -> str:
    """Instruction for suggesting a concise email subject and preheader."""
    lines = [
        "You are an editorial assistant writing an email subject line and preview text (preheader)",
        "for a newsletter campaign based strictly on the campaign body below.",
        "Guidelines:",
        "- Write in the same language as the campaign body.",
        "- Subject: clear, specific, ideally 35-65 characters, no clickbait, no line breaks.",
        "- Preheader: complements the subject without repeating it, 60-110 chars, no line breaks.",
        "- Do not invent facts, offers, dates or links that are not in the body.",
        "- Do not include merge tags like {{first_name}} or raw HTML.",
    ]
    if current_subject.strip():
        lines.append(f"\nCurrent subject (for reference, refine): {current_subject.strip()}")
    if current_preheader.strip():
        lines.append(f"Current preheader (for reference): {current_preheader.strip()}")
    lines.append("\nCampaign body:\n---\n" + body_text + "\n---")
    return "\n".join(lines)


def build_digest_prompt(*, articles: Sequence[CardHit], tone: str = "") -> str:
    """Instruction for drafting a short digest heading, intro, subject and preheader."""
    lines = [
        "You are an editorial assistant drafting a newsletter digest from the chosen articles.",
        "Guidelines:",
        "- Write in the same language as the articles.",
        "- Subject: concise and specific (35-65 characters), no line breaks.",
        "- Preheader: complements the subject (60-110 characters), no line breaks.",
        "- Heading: short digest title (under 80 characters), no line breaks.",
        "- Intro: 1-2 short welcoming paragraphs introducing the themes (plain text, no HTML).",
        "- Do not invent facts or articles outside the list below.",
        "- Do not include merge tags like {{first_name}}.",
    ]
    clean_tone = sanitize_header_suggestion(tone, max_length=200)
    if clean_tone:
        lines.append(f"\nEditorial note / tone: {clean_tone}")
    lines.append("\nChosen articles:")
    for idx, art in enumerate(articles, start=1):
        excerpt = art.excerpt.strip()
        lines.append(f"{idx}. {art.title.strip()}")
        if excerpt:
            lines.append(f"   Summary: {excerpt}")
    return "\n".join(lines)
