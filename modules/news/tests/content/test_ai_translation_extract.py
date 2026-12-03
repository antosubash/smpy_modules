"""Unit tests for news AI article draft translation extraction, apply, and chunking (#393)."""

from __future__ import annotations

from copy import deepcopy

from news.content.translation.chunking import chunk_entries
from news.content.translation.extract import apply_article_draft, extract_article_draft


def test_extract_and_apply_article_round_trip_preserves_non_prose_fields() -> None:
    draft_data = {
        "content": [
            {
                "type": "Paragraph",
                "props": {
                    "id": "p-1",
                    "text": "Breaking update from the field.",
                    "align": "left",
                },
            },
            {
                "type": "Image",
                "props": {
                    "id": "img-1",
                    "src": "https://cdn.example/photo.jpg",
                    "alt": "Field researchers",
                    "caption": "Taken this morning",
                    "href": "/gallery/1",
                    "width": "800",
                },
            },
        ],
        "root": {"props": {"title": "Article root"}},
    }

    extracted = extract_article_draft(
        title="Annual report",
        meta_description="Highlights from this year",
        draft_data=draft_data,
    )

    assert "Annual report" in extracted.strings
    assert "Highlights from this year" in extracted.strings
    assert "Breaking update from the field." in extracted.strings
    assert "Field researchers" in extracted.strings
    assert "Taken this morning" in extracted.strings

    for forbidden in ("p-1", "img-1", "left", "https://cdn.example/photo.jpg", "/gallery/1", "800"):
        assert forbidden not in extracted.strings

    base_snapshot = {
        "title": "Annual report",
        "meta_description": "Highlights from this year",
        "draft_data": deepcopy(draft_data),
    }
    applied = apply_article_draft(
        base_snapshot, extracted.paths, [f"DE:{s}" for s in extracted.strings]
    )

    assert applied["title"] == "DE:Annual report"
    assert applied["meta_description"] == "DE:Highlights from this year"

    p_props = applied["draft_data"]["content"][0]["props"]
    assert p_props["text"] == "DE:Breaking update from the field."
    assert p_props["id"] == "p-1"
    assert p_props["align"] == "left"

    img_props = applied["draft_data"]["content"][1]["props"]
    assert img_props["alt"] == "DE:Field researchers"
    assert img_props["caption"] == "DE:Taken this morning"
    assert img_props["src"] == "https://cdn.example/photo.jpg"
    assert img_props["href"] == "/gallery/1"
    assert img_props["width"] == "800"


def test_chunk_entries_assigns_news_idempotency_keys() -> None:
    strings = ["one", "two", "three"]
    paths = [[f"k{i}"] for i in range(3)]
    chunks = chunk_entries(strings, paths, job_id=7, max_items=2, max_chars=100)
    assert len(chunks) == 2
    assert [c["idempotency_key"] for c in chunks] == ["news-tr:7:c0", "news-tr:7:c1"]
