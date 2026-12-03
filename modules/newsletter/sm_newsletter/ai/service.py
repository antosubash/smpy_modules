"""Newsletter AI suggestion services: subject/preheader and digest drafting.

Nothing here mutates a campaign row or advances a revision. All outputs are
suggestions returned to the editor; the user reviews, edits and saves them
through the normal ``expected_revision``-guarded PATCH flow.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.ai.client import call_fast
from sm_newsletter.ai.prompts import (
    MAX_HEADING_CHARS,
    MAX_PREHEADER_CHARS,
    MAX_SUBJECT_CHARS,
    build_digest_prompt,
    build_subject_prompt,
    extract_body_text,
    intro_to_richtext_html,
    sanitize_header_suggestion,
    sanitize_intro_text,
)
from sm_newsletter.content import cards
from sm_newsletter.content.blocks import dump_body, parse_body
from sm_newsletter.content.integrations import news
from sm_newsletter.core.clock import utcnow
from sm_newsletter.core.errors import EmptyCampaign, NotFound

SOURCE_SUGGEST_SUBJECT = "newsletter:suggest_subject"
SOURCE_DRAFT_FROM_ARTICLES = "newsletter:draft_from_articles"


class _SubjectModelOutput(BaseModel):
    subject: str
    preheader: str


class _DigestModelOutput(BaseModel):
    subject: str
    preheader: str
    heading: str
    intro: str


@dataclass(frozen=True)
class SuggestSubjectResult:
    subject: str
    preheader: str
    model: str


@dataclass(frozen=True)
class DraftFromArticlesResult:
    subject: str
    preheader: str
    intro: str
    blocks: list[dict[str, Any]]
    model: str


async def suggest_subject(
    *,
    body: object,
    current_subject: str = "",
    current_preheader: str = "",
    request_charge: Any,
) -> SuggestSubjectResult:
    """Suggest a subject line and preheader from a validated campaign body."""
    blocks = parse_body(body)
    body_text = extract_body_text(blocks)
    if not body_text:
        raise EmptyCampaign("Add text content to the campaign before asking for a suggestion")

    instruction = build_subject_prompt(
        body_text=body_text,
        current_subject=current_subject,
        current_preheader=current_preheader,
    )
    output, model_name = await call_fast(
        instruction,
        _SubjectModelOutput,
        source=SOURCE_SUGGEST_SUBJECT,
        request_charge=request_charge,
    )
    subject = sanitize_header_suggestion(output.subject, max_length=MAX_SUBJECT_CHARS)
    preheader = sanitize_header_suggestion(output.preheader, max_length=MAX_PREHEADER_CHARS)
    if not subject:
        raise HTTPException(status_code=502, detail="invalid_output")
    return SuggestSubjectResult(subject=subject, preheader=preheader, model=model_name)


async def draft_from_articles(
    app: Any,
    session: AsyncSession,
    *,
    tenant_id: str,
    article_ids: Sequence[int],
    tone: str = "",
    request_charge: Any,
) -> DraftFromArticlesResult:
    """Draft a digest body (heading, short intro, ArticleCard snapshots) from chosen articles.

    Articles are read strictly through ``content/integrations/news`` for ``tenant_id``;
    any unpublished, missing or foreign-tenant id is refused with 404 before calling AI.
    """
    unique_ids = list(dict.fromkeys(article_ids))
    hits = []
    for aid in unique_ids:
        hit = await news.card(app, session, tenant_id=tenant_id, source_id=aid)
        if hit is None:
            raise NotFound("One or more chosen articles were not found or are not published")
        hits.append(hit)

    now = utcnow()
    card_blocks = [
        {
            "type": "ArticleCard",
            "props": cards.snapshot_props(hit, block_id=uuid4().hex[:12], now=now),
        }
        for hit in hits
    ]

    instruction = build_digest_prompt(articles=hits, tone=tone)
    output, model_name = await call_fast(
        instruction,
        _DigestModelOutput,
        source=SOURCE_DRAFT_FROM_ARTICLES,
        request_charge=request_charge,
    )

    subject = sanitize_header_suggestion(output.subject, max_length=MAX_SUBJECT_CHARS)
    preheader = sanitize_header_suggestion(output.preheader, max_length=MAX_PREHEADER_CHARS)
    heading = sanitize_header_suggestion(output.heading, max_length=MAX_HEADING_CHARS)
    intro = sanitize_intro_text(output.intro)
    intro_html = intro_to_richtext_html(intro)

    raw_blocks: list[dict[str, Any]] = []
    if heading:
        raw_blocks.append(
            {
                "type": "Heading",
                "props": {
                    "id": uuid4().hex[:12],
                    "text": heading,
                    "level": "1",
                    "align": "left",
                },
            }
        )
    if intro_html:
        raw_blocks.append(
            {
                "type": "RichText",
                "props": {"id": uuid4().hex[:12], "html": intro_html},
            }
        )
    raw_blocks.extend(card_blocks)

    validated = dump_body(parse_body(raw_blocks))
    return DraftFromArticlesResult(
        subject=subject,
        preheader=preheader,
        intro=intro,
        blocks=validated,
        model=model_name,
    )
