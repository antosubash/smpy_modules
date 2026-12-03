"""The review queue: completed prompt results of a collection, by id.

Only untrashed images and groups; a stranger never reaches here (the route
loads the collection through the edit policy). Rows are an editor's, so the
output is always shown (``output_visible``).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from sm_images.models import Collection, Group, Image, Prompt, PromptResult
from sm_images.models.enums import ReviewStatus, StepStatus
from sm_images.pipeline.ai.review import step_label, step_schema, version_of
from sm_images.web.schemas.review import ReviewItemOut
from sm_images.web.services import present

__all__ = ["item_out", "items_out", "page"]


async def items_out(
    db: Any, collection: Collection, pairs: list[tuple[PromptResult, Prompt | None]]
) -> list[ReviewItemOut]:
    """Rows as queue items: one query for the images, one for the groups."""
    image_ids = {r.image_id for r, _ in pairs if r.image_id is not None}
    group_ids = {r.group_id for r, _ in pairs if r.group_id is not None}
    shown: dict[Any, Any] = {}
    if image_ids:
        rows = (await db.execute(select(Image).where(Image.id.in_(image_ids)))).scalars()
        shown = {i.id: i for i in await present.present(db, collection, list(rows))}
    names: dict[Any, str] = {}
    if group_ids:
        stmt = select(Group.id, Group.key).where(Group.id.in_(group_ids))
        names = dict((await db.execute(stmt)).all())
    out = []
    for row, prompt in pairs:
        stale = (
            prompt is not None
            and row.prompt_revision is not None
            and row.prompt_revision != prompt.revision
        )
        extra: dict[str, Any] = {}
        if row.image_id in shown:
            pic = shown[row.image_id]
            extra = {"filename": pic.filename, "thumb_url": pic.thumb_url}
        elif row.group_id is not None:
            extra = {"group_key": names.get(row.group_id)}
        out.append(
            ReviewItemOut.model_validate(
                {
                    **row.model_dump(),
                    "history": list(row.history or []),
                    "stale": stale,
                    "version": version_of(row),
                    "prompt_name": prompt.name if prompt is not None else step_label(row.step),
                    "output_schema": (
                        prompt.output_schema if prompt is not None else step_schema(row.step)
                    ),
                    **extra,
                }
            )
        )
    return out


async def item_out(
    db: Any, collection: Collection, row: PromptResult, prompt: Prompt | None
) -> ReviewItemOut:
    return (await items_out(db, collection, [(row, prompt)]))[0]


async def page(
    db: Any,
    collection: Collection,
    *,
    status: ReviewStatus | None,
    prompt_id: Any,
    limit: int,
    after: int | None,
) -> tuple[list[ReviewItemOut], int | None]:
    in_collection = (Prompt.collection_id == collection.id) | (
        PromptResult.step.is_not(None) & (Image.collection_id == collection.id)
    )
    reviewable = (PromptResult.status == StepStatus.COMPLETED) | (
        (PromptResult.status == StepStatus.FAILED)
        & PromptResult.review_status.in_((ReviewStatus.ACCEPTED, ReviewStatus.CORRECTED))
    )
    stmt = (
        select(PromptResult, Prompt)
        .outerjoin(Prompt, Prompt.id == PromptResult.prompt_id)
        .outerjoin(Image, Image.id == PromptResult.image_id)
        .outerjoin(Group, Group.id == PromptResult.group_id)
        .where(
            in_collection,
            reviewable,
            (PromptResult.image_id.is_(None)) | (Image.is_deleted.is_(False)),
            (PromptResult.group_id.is_(None)) | (Group.collection_id == collection.id),
        )
        .order_by(PromptResult.id)
        .limit(limit + 1)
    )
    if status is not None:
        stmt = stmt.where(PromptResult.review_status == status)
    if prompt_id is not None:
        stmt = stmt.where(PromptResult.prompt_id == prompt_id)
    if after is not None:
        stmt = stmt.where(PromptResult.id > after)
    found = list((await db.execute(stmt)).all())
    more = len(found) > limit
    found = found[:limit]
    items = await items_out(db, collection, [(r, p) for r, p in found])
    return items, (found[-1][0].id if more and found else None)
