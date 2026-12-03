"""Optional AI suggestion endpoints: subject/preheader and digest drafting (#394).

``bind_admin`` first on the router, ``newsletter.edit`` after it, CSRF outermost
from ``module.register_routes``. Neither route mutates any campaign row; every
response carries ``Cache-Control: private, no-store``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.permissions import RequiresPermission
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.ai import ai_request_dependency, draft_from_articles, suggest_subject
from sm_newsletter.core import constants
from sm_newsletter.core.tenancy import bind_admin
from sm_newsletter.web.schemas.ai import (
    DraftFromArticlesIn,
    DraftFromArticlesOut,
    SuggestSubjectIn,
    SuggestSubjectOut,
)
from sm_newsletter.web.schemas.campaigns import parse_payload

router = APIRouter(
    dependencies=[Depends(bind_admin), Depends(RequiresPermission(constants.PERM_EDIT))]
)

_NO_STORE = "private, no-store"


@router.post("/ai/suggest-subject", response_model=SuggestSubjectOut)
async def suggest_subject_route(
    response: Response,
    payload: Any = Body(...),
    charge: Any = ai_request_dependency(),
) -> SuggestSubjectOut:
    data = parse_payload(SuggestSubjectIn, payload)
    result = await suggest_subject(
        body=data.body,
        current_subject=data.subject,
        current_preheader=data.preheader,
        request_charge=charge,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return SuggestSubjectOut(
        subject=result.subject,
        preheader=result.preheader,
        model=result.model,
    )


@router.post("/ai/draft-from-articles", response_model=DraftFromArticlesOut)
async def draft_from_articles_route(
    request: Request,
    response: Response,
    payload: Any = Body(...),
    tenant: str = Depends(bind_admin),
    db: AsyncSession = Depends(get_db),
    charge: Any = ai_request_dependency(),
) -> DraftFromArticlesOut:
    data = parse_payload(DraftFromArticlesIn, payload)
    result = await draft_from_articles(
        request.app,
        db,
        tenant_id=tenant,
        article_ids=data.article_ids,
        tone=data.tone,
        request_charge=charge,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return DraftFromArticlesOut(
        subject=result.subject,
        preheader=result.preheader,
        intro=result.intro,
        blocks=result.blocks,
        model=result.model,
    )
