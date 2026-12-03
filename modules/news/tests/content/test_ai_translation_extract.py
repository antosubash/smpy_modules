"""Unit tests for news AI article draft translation extraction, apply, and chunking (#393)."""

from __future__ import annotations

from copy import deepcopy

import pytest
from news.content.translation.chunking import (
    chunk_entries,
    reassemble_entries,
    verify_and_unmask_chunk,
)
from news.content.translation.extract import apply_article_draft, extract_article_draft
from news.content.translation.protect import mask_markdown, unmask_markdown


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


def test_news_markdown_protection_rejects_mutated_placeholders() -> None:
    text = "See [report](https://news.example/r1) and `metric_v2`."
    masked, tokens = mask_markdown(text)
    assert "https://news.example/r1" not in masked
    assert "`metric_v2`" not in masked

    restored = unmask_markdown(masked.replace("See [report]", "Siehe [Bericht]"), tokens)
    assert restored == "Siehe [Bericht](https://news.example/r1) and `metric_v2`."

    with pytest.raises(ValueError, match="missing or altered"):
        unmask_markdown(masked.replace("[[URL_0]]", "https://mutated.example"), tokens)


def test_news_markdown_protection_handles_nested_parentheses_in_url() -> None:
    text = "See [manual](https://docs.example/(en)/guide) now."
    masked, tokens = mask_markdown(text)
    assert masked == "See [manual]([[URL_0]]) now."
    assert tokens == [["[[URL_0]]", "https://docs.example/(en)/guide"]]
    assert "/guide" not in masked

    restored = unmask_markdown("Siehe [Handbuch]([[URL_0]]) jetzt.", tokens)
    assert restored == "Siehe [Handbuch](https://docs.example/(en)/guide) jetzt."

    with pytest.raises(ValueError, match="missing or altered"):
        unmask_markdown("Siehe [Handbuch](https://docs.example/(en)/Anleitung) jetzt.", tokens)


def test_news_code_block_translates_caption_while_preserving_code_and_language() -> None:
    draft_data = {
        "content": [
            {
                "type": "Code",
                "props": {
                    "id": "code-1",
                    "code": "const x = 42;",
                    "language": "typescript",
                    "caption": "Example snippet",
                },
            }
        ],
        "root": {"props": {}},
    }
    extracted = extract_article_draft(title="Post", meta_description=None, draft_data=draft_data)
    assert "Example snippet" in extracted.strings
    assert "const x = 42;" not in extracted.strings
    assert "typescript" not in extracted.strings

    applied = apply_article_draft(
        {"title": "Post", "meta_description": None, "draft_data": deepcopy(draft_data)},
        extracted.paths,
        [f"DE:{s}" for s in extracted.strings],
    )
    code_props = applied["draft_data"]["content"][0]["props"]
    assert code_props["caption"] == "DE:Example snippet"
    assert code_props["code"] == "const x = 42;"
    assert code_props["language"] == "typescript"


def test_news_sources_embed_and_gallery_translate_prose_and_keep_urls_verbatim() -> None:
    draft_data = {
        "content": [
            {
                "type": "Sources",
                "props": {
                    "id": "src-1",
                    "title": "Sources",
                    "items": (
                        "Annual report | https://example.org/report.pdf\n"
                        "Interview note"
                    ),
                },
            },
            {
                "type": "Embed",
                "props": {
                    "id": "emb-1",
                    "url": "https://player.example/embed/42",
                    "title": "Climate chart",
                    "ratio": "16/9",
                },
            },
            {
                "type": "Gallery",
                "props": {
                    "id": "gal-1",
                    "images": (
                        "https://cdn.example/a.jpg | Mountain sunrise | Alps view\n"
                        "https://cdn.example/b.jpg | River valley"
                    ),
                    "columns": "2",
                },
            },
        ],
        "root": {"props": {}},
    }
    extracted = extract_article_draft(title="Post", meta_description=None, draft_data=draft_data)

    for expected in (
        "Sources",
        "Annual report",
        "Interview note",
        "Climate chart",
        "Mountain sunrise",
        "Alps view",
        "River valley",
    ):
        assert expected in extracted.strings

    for forbidden in (
        "https://example.org/report.pdf",
        "https://player.example/embed/42",
        "16/9",
        "https://cdn.example/a.jpg",
        "https://cdn.example/b.jpg",
        "2",
    ):
        assert forbidden not in extracted.strings

    applied = apply_article_draft(
        {"title": "Post", "meta_description": None, "draft_data": deepcopy(draft_data)},
        extracted.paths,
        [f"DE:{s}" for s in extracted.strings],
    )
    src_props = applied["draft_data"]["content"][0]["props"]
    assert src_props["title"] == "DE:Sources"
    assert src_props["items"] == (
        "DE:Annual report | https://example.org/report.pdf\n"
        "DE:Interview note"
    )

    emb_props = applied["draft_data"]["content"][1]["props"]
    assert emb_props["title"] == "DE:Climate chart"
    assert emb_props["url"] == "https://player.example/embed/42"
    assert emb_props["ratio"] == "16/9"

    gal_props = applied["draft_data"]["content"][2]["props"]
    assert gal_props["images"] == (
        "https://cdn.example/a.jpg | DE:Mountain sunrise | DE:Alps view\n"
        "https://cdn.example/b.jpg | DE:River valley"
    )


def test_news_oversized_10k_markdown_field_splits_and_round_trips() -> None:
    para = "News body with [source](https://example.org/s) and `ref_1` text. " * 6
    big_field = "\n\n".join(f"Part {i}: {para}" for i in range(30))
    assert len(big_field) > 10_000

    chunks = chunk_entries([big_field], [["draft_data", "content", 0, "props", "text"]], job_id=5)
    assert len(chunks) >= 4
    for chunk in chunks:
        assert sum(len(s) for s in chunk["strings"]) <= 3000

    translated_map = {
        str(c["index"]): verify_and_unmask_chunk(c, c["strings"]) for c in chunks
    }
    paths, reassembled = reassemble_entries(chunks, translated_map)
    assert paths == [["draft_data", "content", 0, "props", "text"]]
    assert reassembled == [big_field]
