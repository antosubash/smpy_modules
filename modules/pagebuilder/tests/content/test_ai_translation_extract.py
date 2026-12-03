"""Unit tests for pagebuilder AI draft translation extraction, apply, and chunking (#393)."""

from __future__ import annotations

from copy import deepcopy

import pytest
from pagebuilder.content.translation.chunking import (
    chunk_entries,
    reassemble_entries,
    verify_and_unmask_chunk,
)
from pagebuilder.content.translation.extract import apply_page_draft, extract_page_draft
from pagebuilder.content.translation.protect import mask_markdown, unmask_markdown


def test_extract_and_apply_round_trip_preserves_non_prose_fields() -> None:
    draft_data = {
        "content": [
            {
                "type": "Hero",
                "props": {
                    "id": "hero-1",
                    "heading": "Welcome home",
                    "subtext": "Built for everyone",
                    "buttonLabel": "Get started",
                    "buttonHref": "/signup",
                    "imageUrl": "https://cdn.example/hero.jpg",
                    "align": "center",
                    "backgroundColor": "#112233",
                    "variant": "dark",
                },
            },
            {
                "type": "Faq",
                "props": {
                    "id": "faq-2",
                    "items": [
                        {
                            "question": "How does it work?",
                            "answer": "Click and go.",
                            "href": "https://docs.example/faq",
                        }
                    ],
                },
            },
        ],
        "root": {"props": {"title": "Root title"}},
    }

    extracted = extract_page_draft(
        title="Home",
        meta_title="Home — Acme",
        meta_description="Welcome to Acme",
        draft_data=draft_data,
    )

    assert "Home" in extracted.strings
    assert "Home — Acme" in extracted.strings
    assert "Welcome to Acme" in extracted.strings
    assert "Welcome home" in extracted.strings
    assert "Built for everyone" in extracted.strings
    assert "Get started" in extracted.strings
    assert "How does it work?" in extracted.strings
    assert "Click and go." in extracted.strings

    # Non-prose fields must never be extracted.
    for forbidden in (
        "hero-1",
        "faq-2",
        "/signup",
        "https://cdn.example/hero.jpg",
        "https://docs.example/faq",
        "center",
        "#112233",
        "dark",
    ):
        assert forbidden not in extracted.strings

    base_snapshot = {
        "title": "Home",
        "meta_title": "Home — Acme",
        "meta_description": "Welcome to Acme",
        "draft_data": deepcopy(draft_data),
    }
    translations = [f"DE:{s}" for s in extracted.strings]
    applied = apply_page_draft(base_snapshot, extracted.paths, translations)

    assert applied["title"] == "DE:Home"
    assert applied["meta_title"] == "DE:Home — Acme"
    assert applied["meta_description"] == "DE:Welcome to Acme"

    hero_props = applied["draft_data"]["content"][0]["props"]
    assert hero_props["heading"] == "DE:Welcome home"
    assert hero_props["subtext"] == "DE:Built for everyone"
    assert hero_props["buttonLabel"] == "DE:Get started"
    assert hero_props["id"] == "hero-1"
    assert hero_props["buttonHref"] == "/signup"
    assert hero_props["imageUrl"] == "https://cdn.example/hero.jpg"
    assert hero_props["align"] == "center"
    assert hero_props["backgroundColor"] == "#112233"
    assert hero_props["variant"] == "dark"

    faq_item = applied["draft_data"]["content"][1]["props"]["items"][0]
    assert faq_item["question"] == "DE:How does it work?"
    assert faq_item["answer"] == "DE:Click and go."
    assert faq_item["href"] == "https://docs.example/faq"


def test_chunk_entries_splits_and_assigns_deterministic_idempotency_keys() -> None:
    strings = ["alpha", "bravo", "charlie", "delta", "echo"]
    paths = [[f"p{i}"] for i in range(len(strings))]

    chunks = chunk_entries(strings, paths, job_id=42, max_items=2, max_chars=100)
    assert len(chunks) == 3
    assert [c["index"] for c in chunks] == [0, 1, 2]
    assert [c["idempotency_key"] for c in chunks] == [
        "pb-tr:42:c0",
        "pb-tr:42:c1",
        "pb-tr:42:c2",
    ]
    assert [c["strings"] for c in chunks] == [
        ["alpha", "bravo"],
        ["charlie", "delta"],
        ["echo"],
    ]


def test_markdown_protection_masks_code_and_urls_and_rejects_mutations() -> None:
    text = (
        "Read [the guide](https://docs.example.com/start) and run `uv sync`.\n\n"
        "```python\nprint('hello_world')\n```"
    )
    masked, tokens = mask_markdown(text)
    assert "https://docs.example.com/start" not in masked
    assert "`uv sync`" not in masked
    assert "print('hello_world')" not in masked
    assert "[[URL_0]]" in masked
    assert "[[CODE_0]]" in masked
    assert "[[CODE_1]]" in masked

    translated = masked.replace("Read [the guide]", "Lies [die Anleitung]")
    restored = unmask_markdown(translated, tokens)
    assert restored.startswith("Lies [die Anleitung](https://docs.example.com/start)")
    assert "`uv sync`" in restored
    assert "```python\nprint('hello_world')\n```" in restored

    # Mutated or dropped placeholder must be rejected.
    with pytest.raises(ValueError, match="missing or altered"):
        unmask_markdown(translated.replace("[[URL_0]]", "https://evil.example"), tokens)
    with pytest.raises(ValueError, match="missing or altered"):
        unmask_markdown(translated.replace("[[CODE_0]]", ""), tokens)


def test_markdown_protection_handles_nested_parentheses_in_url() -> None:
    text = "Open [manual](https://docs.example/(en)/guide) for details."
    masked, tokens = mask_markdown(text)
    assert masked == "Open [manual]([[URL_0]]) for details."
    assert tokens == [["[[URL_0]]", "https://docs.example/(en)/guide"]]
    assert "/guide" not in masked

    restored = unmask_markdown("Öffne [Handbuch]([[URL_0]]) für Details.", tokens)
    assert restored == "Öffne [Handbuch](https://docs.example/(en)/guide) für Details."

    with pytest.raises(ValueError, match="missing or altered"):
        unmask_markdown(
            "Öffne [Handbuch](https://docs.example/(en)/Anleitung) für Details.", tokens
        )


def test_oversized_10k_markdown_field_splits_within_budget_and_round_trips() -> None:
    para = (
        "This is a paragraph with [a link](https://example.org/doc) and `code_id` "
        "followed by prose sentences. "
    ) * 5
    big_field = "\n\n".join(f"Section {i}: {para}" for i in range(25))
    assert len(big_field) > 10_000

    chunks = chunk_entries([big_field], [["draft_data", "content", 0, "props", "body"]], job_id=9)
    assert len(chunks) >= 4
    for chunk in chunks:
        assert sum(len(s) for s in chunk["strings"]) <= 3000

    translated_map: dict[str, list[str]] = {}
    for chunk in chunks:
        translated_map[str(chunk["index"])] = verify_and_unmask_chunk(chunk, chunk["strings"])

    paths, reassembled = reassemble_entries(chunks, translated_map)
    assert paths == [["draft_data", "content", 0, "props", "body"]]
    assert reassembled == [big_field]
