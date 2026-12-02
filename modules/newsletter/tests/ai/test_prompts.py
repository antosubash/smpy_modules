"""Unit tests for newsletter AI prompt building and output sanitisation."""

from __future__ import annotations

from sm_newsletter.ai.prompts import (
    MAX_PROMPT_BODY_CHARS,
    build_digest_prompt,
    build_subject_prompt,
    extract_body_text,
    intro_to_richtext_html,
    sanitize_header_suggestion,
    sanitize_intro_text,
)
from sm_newsletter.content.blocks import parse_body
from sm_newsletter.content.integrations.hits import CardHit


def test_extract_body_text_reads_only_campaign_content():
    blocks = parse_body(
        [
            {"type": "Heading", "props": {"id": "h1", "text": "Spring Release", "level": "1"}},
            {
                "type": "RichText",
                "props": {"id": "r1", "html": "<p>We shipped <strong>three</strong> updates.</p>"},
            },
            {
                "type": "ArticleCard",
                "props": {
                    "id": "a1",
                    "source_id": 7,
                    "title": "Faster Maps",
                    "excerpt": "Vector tiles load twice as fast.",
                    "url": "/news/faster-maps",
                    "snapshot_at": "2026-11-01T00:00:00+00:00",
                },
            },
            {"type": "Spacer", "props": {"id": "s1", "size": "md"}},
            {"type": "Divider", "props": {"id": "d1"}},
            {
                "type": "Button",
                "props": {"id": "b1", "label": "Read release notes", "href": "/notes"},
            },
        ]
    )
    text = extract_body_text(blocks)
    assert "Spring Release" in text
    assert "We shipped three updates." in text
    assert "Faster Maps" in text
    assert "Vector tiles load twice as fast." in text
    assert "Read release notes" in text
    assert "<strong>" not in text
    assert "/news/faster-maps" not in text


def test_extract_body_text_empty_for_layout_only_blocks():
    blocks = parse_body(
        [
            {"type": "Spacer", "props": {"id": "s1", "size": "md"}},
            {"type": "Divider", "props": {"id": "d1"}},
        ]
    )
    assert extract_body_text(blocks) == ""


def test_extract_body_text_caps_length():
    blocks = parse_body(
        [{"type": "RichText", "props": {"id": "r1", "html": f"<p>{'a' * 12000}</p>"}}]
    )
    assert len(extract_body_text(blocks)) <= MAX_PROMPT_BODY_CHARS


def test_sanitize_header_suggestion_strips_controls_and_merge_braces():
    raw = "  Spring\r\nRelease\x00 for {{first_name}}  "
    assert sanitize_header_suggestion(raw, max_length=300) == "Spring Release for first_name"
    assert len(sanitize_header_suggestion("x" * 400, max_length=50)) == 50


def test_intro_to_richtext_html_escapes_and_splits_paragraphs():
    raw = "Hello <script>alert(1)</script> {{first_name}}\n\nSecond paragraph & more."
    cleaned = sanitize_intro_text(raw)
    assert "{{" not in cleaned
    html_out = intro_to_richtext_html(raw)
    assert "<script>" not in html_out
    assert html_out == (
        "<p>Hello &lt;script&gt;alert(1)&lt;/script&gt; first_name</p>"
        "<p>Second paragraph &amp; more.</p>"
    )


def test_build_prompts_include_only_content():
    subject_prompt = build_subject_prompt(
        body_text="New climate dataset published.",
        current_subject="Update",
        current_preheader="Read more",
    )
    assert "New climate dataset published." in subject_prompt
    assert "Update" in subject_prompt
    assert "Read more" in subject_prompt

    digest_prompt = build_digest_prompt(
        articles=[
            CardHit(
                kind="article",
                source_id=1,
                title="Solar Growth",
                excerpt="Record capacity added.",
                image_url="",
                url="/news/solar",
                locale="en",
            )
        ],
        tone="Friendly monthly wrap-up",
    )
    assert "Solar Growth" in digest_prompt
    assert "Record capacity added." in digest_prompt
    assert "Friendly monthly wrap-up" in digest_prompt
    assert "/news/solar" not in digest_prompt
