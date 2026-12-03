"""Bounded chunking, Markdown protection, and reassembly for AI draft translation."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from pagebuilder.content.translation.extract import FieldPath
from pagebuilder.content.translation.protect import (
    mask_markdown,
    split_oversized_text,
    unmask_markdown,
)

DEFAULT_MAX_CHARS = 3000
DEFAULT_MAX_ITEMS = 30


class TranslationChunkOutput(BaseModel):
    """Structured output returned by one metered ``sm_ai.contracts.call``."""

    translations: list[str]


def _make_chunk(
    chunk_idx: int,
    *,
    job_id: int,
    key_prefix: str,
    strings: list[str],
    paths: list[FieldPath],
    entry_indices: list[int],
    tokens: list[list[list[str]]],
) -> dict[str, Any]:
    return {
        "index": chunk_idx,
        "strings": strings,
        "paths": paths,
        "entry_indices": entry_indices,
        "tokens": tokens,
        "idempotency_key": f"{key_prefix}:{job_id}:c{chunk_idx}",
        "claimed": False,
    }


def chunk_entries(
    strings: list[str],
    paths: list[FieldPath],
    *,
    job_id: int,
    key_prefix: str = "pb-tr",
    max_chars: int = DEFAULT_MAX_CHARS,
    max_items: int = DEFAULT_MAX_ITEMS,
) -> list[dict[str, Any]]:
    """Mask code/URLs, split oversized fields, and pack into bounded chunks."""
    expanded: list[tuple[str, FieldPath, int, list[list[str]]]] = []
    for entry_idx, (raw_text, path) in enumerate(zip(strings, paths, strict=True)):
        masked, all_tokens = mask_markdown(raw_text)
        for segment in split_oversized_text(masked, max_chars):
            seg_tokens = [pair for pair in all_tokens if pair[0] in segment]
            expanded.append((segment, path, entry_idx, seg_tokens))

    chunks: list[dict[str, Any]] = []
    cur_strings: list[str] = []
    cur_paths: list[FieldPath] = []
    cur_indices: list[int] = []
    cur_tokens: list[list[list[str]]] = []
    cur_chars = 0

    for text, path, entry_idx, seg_tokens in expanded:
        text_len = len(text)
        would_exceed = cur_strings and (
            len(cur_strings) >= max_items or cur_chars + text_len > max_chars
        )
        if would_exceed:
            chunks.append(
                _make_chunk(
                    len(chunks),
                    job_id=job_id,
                    key_prefix=key_prefix,
                    strings=cur_strings,
                    paths=cur_paths,
                    entry_indices=cur_indices,
                    tokens=cur_tokens,
                )
            )
            cur_strings, cur_paths, cur_indices, cur_tokens = [], [], [], []
            cur_chars = 0
        cur_strings.append(text)
        cur_paths.append(path)
        cur_indices.append(entry_idx)
        cur_tokens.append(seg_tokens)
        cur_chars += text_len

    if cur_strings:
        chunks.append(
            _make_chunk(
                len(chunks),
                job_id=job_id,
                key_prefix=key_prefix,
                strings=cur_strings,
                paths=cur_paths,
                entry_indices=cur_indices,
                tokens=cur_tokens,
            )
        )
    return chunks


def verify_and_unmask_chunk(chunk: dict[str, Any], raw_translations: list[str]) -> list[str]:
    """Validate count and Markdown placeholders for one chunk, returning unmasked strings."""
    expected_strings: list[str] = chunk["strings"]
    if len(raw_translations) != len(expected_strings):
        raise ValueError("Translation array length mismatch")
    token_lists: list[list[list[str]]] = chunk.get("tokens") or [[] for _ in expected_strings]
    return [
        unmask_markdown(text, tokens)
        for text, tokens in zip(raw_translations, token_lists, strict=True)
    ]


def reassemble_entries(
    chunks: list[dict[str, Any]],
    translated_map: dict[str, list[str]],
) -> tuple[list[FieldPath], list[str | None]]:
    """Rejoin multi-segment oversized fields in original entry order."""
    by_entry: dict[int, tuple[FieldPath, list[str]]] = {}
    fallback_idx = 0
    for chunk in chunks:
        paths: list[FieldPath] = chunk["paths"]
        translated: list[str] = translated_map.get(str(chunk["index"]), [])
        indices: list[int] = chunk.get("entry_indices") or list(
            range(fallback_idx, fallback_idx + len(paths))
        )
        fallback_idx += len(paths)
        for entry_idx, path, text in zip(indices, paths, translated, strict=False):
            if entry_idx not in by_entry:
                by_entry[entry_idx] = (path, [text])
            else:
                by_entry[entry_idx][1].append(text)

    ordered_paths: list[FieldPath] = []
    ordered_strings: list[str | None] = []
    for entry_idx in sorted(by_entry):
        path, parts = by_entry[entry_idx]
        ordered_paths.append(path)
        ordered_strings.append("".join(parts))
    return ordered_paths, ordered_strings


def build_translation_prompt(
    strings: list[str],
    *,
    target_locale: str,
    source_locale: str | None = None,
) -> str:
    """Build a strict translation prompt preserving order, count, and placeholders."""
    source_clause = f" from locale '{source_locale}'" if source_locale else ""
    payload = json.dumps(strings, ensure_ascii=False)
    return (
        f"Translate each string in the JSON array below{source_clause} into locale "
        f"'{target_locale}'.\n"
        "Rules:\n"
        "- Return a JSON object with a single key 'translations' containing an array of the "
        f"EXACT same length ({len(strings)}) and order as the input array.\n"
        "- Preserve Markdown formatting, line breaks, and every [[CODE_N]] or [[URL_N]] "
        "placeholder verbatim without renaming, duplicating, or removing any placeholder.\n"
        "- Translate only human-readable prose; do not alter URLs or code identifiers.\n"
        "- Do not merge, split, skip, or add items.\n\n"
        f"Input strings:\n{payload}"
    )
