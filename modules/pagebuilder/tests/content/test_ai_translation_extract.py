"""Unit tests for pagebuilder AI draft translation extraction, apply, and chunking (#393)."""

from __future__ import annotations

from copy import deepcopy

from pagebuilder.content.translation.chunking import chunk_entries
from pagebuilder.content.translation.extract import apply_page_draft, extract_page_draft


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
