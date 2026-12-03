"""Markdown code/URL masking and oversized-field splitting for AI translation (#393)."""

from __future__ import annotations

import re

_FENCED_CODE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
_INLINE_CODE = re.compile(r"`[^`\n]+`")
_PLACEHOLDER = re.compile(r"\[\[(?:CODE|URL)_\d+\]\]")
_PARA_BREAK = re.compile(r"(\n\n+)")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])(\s+)")
_SPACE_BREAK = re.compile(r"(\s+)")


def _mask_markdown_links(text: str, tokens: list[list[str]]) -> str:
    """Mask Markdown link/image URL targets ``](url)`` supporting balanced parentheses."""
    out: list[str] = []
    pos = 0
    n = len(text)
    url_idx = 0

    while pos < n:
        marker = text.find("](", pos)
        if marker == -1:
            out.append(text[pos:])
            break
        out.append(text[pos : marker + 2])
        i = marker + 2
        while i < n and text[i] in " \t":
            out.append(text[i])
            i += 1
        start = i
        if i < n and text[i] == "<":
            i += 1
            while i < n and text[i] != ">":
                if text[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n and text[i] == ">":
                i += 1
        else:
            depth = 0
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif ch in " \t\r\n" and depth == 0:
                    break
                i += 1
        dest = text[start:i]
        if dest:
            placeholder = f"[[URL_{url_idx}]]"
            url_idx += 1
            tokens.append([placeholder, dest])
            out.append(placeholder)
        pos = i
    return "".join(out)


def mask_markdown(text: str) -> tuple[str, list[list[str]]]:
    """Replace fenced code, inline code, and Markdown link targets with stable placeholders."""
    tokens: list[list[str]] = []
    code_idx = 0

    def _sub_code(match: re.Match[str]) -> str:
        nonlocal code_idx
        placeholder = f"[[CODE_{code_idx}]]"
        code_idx += 1
        tokens.append([placeholder, match.group(0)])
        return placeholder

    masked = _FENCED_CODE.sub(_sub_code, text)
    masked = _INLINE_CODE.sub(_sub_code, masked)
    masked = _mask_markdown_links(masked, tokens)
    return masked, tokens


def unmask_markdown(translated: str, tokens: list[list[str]]) -> str:
    """Verify every placeholder survived unchanged, then restore the original spans."""
    for placeholder, _ in tokens:
        if translated.count(placeholder) != 1:
            raise ValueError(f"Placeholder {placeholder} missing or altered in translation")
    restored = translated
    for placeholder, original in reversed(tokens):
        restored = restored.replace(placeholder, original, 1)
    return restored


def _split_keeping_delims(text: str, pattern: re.Pattern[str]) -> list[str]:
    parts = pattern.split(text)
    merged: list[str] = []
    i = 0
    while i < len(parts):
        piece = parts[i]
        if i + 1 < len(parts):
            piece += parts[i + 1]
        if piece:
            merged.append(piece)
        i += 2
    return merged


def _hard_split(text: str, max_chars: int) -> list[str]:
    """Split an indivisible token at ``max_chars`` without slicing inside a placeholder."""
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        end = min(pos + max_chars, n)
        if end < n:
            for match in _PLACEHOLDER.finditer(text):
                if match.start() < end < match.end():
                    end = match.start() if match.start() > pos else match.end()
                    break
        out.append(text[pos:end])
        pos = end
    return out


def _pack(pieces: list[str], max_chars: int) -> list[str]:
    packed: list[str] = []
    buf = ""
    for piece in pieces:
        if len(piece) > max_chars:
            if buf:
                packed.append(buf)
                buf = ""
            packed.extend(_hard_split(piece, max_chars))
            continue
        if buf and len(buf) + len(piece) > max_chars:
            packed.append(buf)
            buf = piece
        else:
            buf += piece
    if buf:
        packed.append(buf)
    return packed


def split_oversized_text(text: str, max_chars: int) -> list[str]:
    """Split ``text`` into segments <= ``max_chars`` such that ``''.join(parts) == text``."""
    if len(text) <= max_chars:
        return [text]

    pieces = _split_keeping_delims(text, _PARA_BREAK)
    refined: list[str] = []
    for para in pieces:
        if len(para) <= max_chars:
            refined.append(para)
            continue
        for sent in _split_keeping_delims(para, _SENTENCE_BREAK):
            if len(sent) <= max_chars:
                refined.append(sent)
            else:
                refined.extend(_split_keeping_delims(sent, _SPACE_BREAK))
    return _pack(refined, max_chars)
