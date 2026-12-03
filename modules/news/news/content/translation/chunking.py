"""Bounded chunking and prompt construction for AI article draft translation."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from news.content.translation.extract import FieldPath

DEFAULT_MAX_CHARS = 3000
DEFAULT_MAX_ITEMS = 30


class TranslationChunkOutput(BaseModel):
    """Structured output returned by one metered ``sm_ai.contracts.call``."""

    translations: list[str]


def chunk_entries(
    strings: list[str],
    paths: list[FieldPath],
    *,
    job_id: int,
    key_prefix: str = "news-tr",
    max_chars: int = DEFAULT_MAX_CHARS,
    max_items: int = DEFAULT_MAX_ITEMS,
) -> list[dict[str, Any]]:
    """Split extracted strings/paths into bounded chunks with deterministic idempotency keys."""
    chunks: list[dict[str, Any]] = []
    current_strings: list[str] = []
    current_paths: list[FieldPath] = []
    current_chars = 0

    for text, path in zip(strings, paths, strict=True):
        text_len = len(text)
        would_exceed = current_strings and (
            len(current_strings) >= max_items or current_chars + text_len > max_chars
        )
        if would_exceed:
            chunk_idx = len(chunks)
            chunks.append(
                {
                    "index": chunk_idx,
                    "strings": current_strings,
                    "paths": current_paths,
                    "idempotency_key": f"{key_prefix}:{job_id}:c{chunk_idx}",
                }
            )
            current_strings = []
            current_paths = []
            current_chars = 0
        current_strings.append(text)
        current_paths.append(path)
        current_chars += text_len

    if current_strings:
        chunk_idx = len(chunks)
        chunks.append(
            {
                "index": chunk_idx,
                "strings": current_strings,
                "paths": current_paths,
                "idempotency_key": f"{key_prefix}:{job_id}:c{chunk_idx}",
            }
        )
    return chunks


def build_translation_prompt(
    strings: list[str],
    *,
    target_locale: str,
    source_locale: str | None = None,
) -> str:
    """Build a strict translation prompt preserving order, count, and Markdown formatting."""
    source_clause = f" from locale '{source_locale}'" if source_locale else ""
    payload = json.dumps(strings, ensure_ascii=False)
    return (
        f"Translate each string in the JSON array below{source_clause} into locale "
        f"'{target_locale}'.\n"
        "Rules:\n"
        "- Return a JSON object with a single key 'translations' containing an array of the "
        f"EXACT same length ({len(strings)}) and order as the input array.\n"
        "- Preserve Markdown formatting, inline links, pipe-delimited URLs, placeholders, "
        "brand names, and line breaks.\n"
        "- Translate only human-readable prose; do not alter URLs or code identifiers.\n"
        "- Do not merge, split, skip, or add items.\n\n"
        f"Input strings:\n{payload}"
    )
