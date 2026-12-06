"""Query sanitization and safe plain-text snippet generation."""

from __future__ import annotations

import html
import re

from sm_search.core.constants import MAX_QUERY_LEN, MAX_QUERY_TOKENS, MAX_SQLITE_TOKENS

_WS_RE = re.compile(r"\s+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def clean_query(raw: str | None) -> str:
    """Trim, collapse whitespace, bound length to ``MAX_QUERY_LEN`` and ``MAX_QUERY_TOKENS``."""
    if not raw:
        return ""
    collapsed = _WS_RE.sub(" ", raw).strip()[:MAX_QUERY_LEN]
    if not collapsed:
        return ""
    tokens = collapsed.split(" ")[:MAX_QUERY_TOKENS]
    return " ".join(tokens)[:MAX_QUERY_LEN].strip()


def tokenize_query(query: str, *, max_tokens: int = MAX_SQLITE_TOKENS) -> list[str]:
    """Split a cleaned query into deduplicated non-empty tokens."""
    cleaned = clean_query(query)
    if not cleaned:
        return []
    seen: list[str] = []
    for tok in cleaned.split(" "):
        low = tok.lower()
        if low and low not in seen:
            seen.append(low)
        if len(seen) >= max_tokens:
            break
    return seen


def strip_plain_text(raw: str) -> str:
    """Remove HTML tags and normalize whitespace so snippets never contain raw HTML."""
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", raw) if ("<" in raw and ">" in raw) else raw
    return _WS_RE.sub(" ", html.unescape(text)).strip()


def build_snippet(
    title: str,
    summary: str,
    body: str,
    query: str,
    *,
    max_len: int = 200,
) -> str:
    """Build a safe plain-text excerpt centered on the first matching query token."""
    clean_summary = strip_plain_text(summary)
    clean_body = strip_plain_text(body)
    haystack = clean_summary if clean_summary else clean_body
    if not haystack:
        return strip_plain_text(title)[:max_len]

    tokens = tokenize_query(query)
    if tokens:
        for candidate in (clean_summary, clean_body):
            if not candidate:
                continue
            low = candidate.lower()
            pos = -1
            for tok in tokens:
                idx = low.find(tok)
                if idx != -1 and (pos == -1 or idx < pos):
                    pos = idx
            if pos != -1:
                start = max(0, pos - 40)
                end = min(len(candidate), start + max_len)
                prefix = "…" if start > 0 else ""
                suffix = "…" if end < len(candidate) else ""
                return f"{prefix}{candidate[start:end].strip()}{suffix}"

    if len(haystack) <= max_len:
        return haystack
    return f"{haystack[: max_len - 1].rstrip()}…"
