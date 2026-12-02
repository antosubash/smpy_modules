"""Request and response schemas for ``/api/newsletter/ai/*``."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from sm_newsletter.content.integrations.hits import MAX_SOURCE_ID
from sm_newsletter.web.schemas.campaigns import Preheader, Subject

MAX_DRAFT_ARTICLES = 10

ArticleId = Annotated[StrictInt, Field(gt=0, le=MAX_SOURCE_ID)]


class SuggestSubjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Any
    """Validated by ``parse_body`` (422 ``invalid_body``)."""
    subject: Subject = ""
    preheader: Preheader = ""


class SuggestSubjectOut(BaseModel):
    subject: str
    preheader: str
    model: str


class DraftFromArticlesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    article_ids: Annotated[list[ArticleId], Field(min_length=1, max_length=MAX_DRAFT_ARTICLES)]
    tone: Annotated[str, Field(max_length=200)] = ""


class DraftFromArticlesOut(BaseModel):
    subject: str
    preheader: str
    intro: str
    blocks: list[dict[str, Any]]
    model: str
