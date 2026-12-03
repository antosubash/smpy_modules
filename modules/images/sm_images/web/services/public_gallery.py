"""A public collection's gallery for the anonymous page and the pagebuilder block.

Only what a visitor may see: an image that is not trashed, whose picture may be
shown (:func:`sm_images.core.access.redaction.ready_clause`, the map's gate) and that has a
``small`` rendition cut from its current display copy - so every tile this
returns is a URL the anonymous twin will answer. Items carry the id, the pixel
size and two URLs; no filename, metadata or location. The caller has already
established that the collection is public (``access.public_collection``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, select

from sm_images.core import constants
from sm_images.core.access import redaction
from sm_images.core.errors import NotFound
from sm_images.models import Collection, Image, PromptResult, Rendition
from sm_images.models.enums import ReviewStatus
from sm_images.pipeline.steps.caption import CAPTION_STEP_ID
from sm_images.web.services import cursor as cursors
from sm_images.web.serving import urls

__all__ = ["gate", "get_one", "page", "visible", "visible_where"]


def visible(stmt: Select[Any], collection: Collection) -> Select[Any]:
    """*stmt* narrowed to the images of *collection* the gallery lists, joined to
    each one's current ``small`` rendition: not trashed, passing the redaction
    gate, and cut from the current display copy. One row per image (a rendition
    is unique per image and size). The gallery and the public counts
    (:mod:`~sm_images.web.services.public_stats`) both go through here."""
    return visible_where(
        stmt, and_(Image.collection_id == collection.id, redaction.ready_clause(collection))
    )


def gate(ids: Sequence[Any], collection: Collection) -> ColumnElement[bool]:
    """The images of the collections *ids* that pass *collection*'s redaction
    gate - for collections sharing one ``redaction.gate_key``, whose clauses
    are the same. The public total ORs one of these per distinct gate."""
    return and_(Image.collection_id.in_(list(ids)), redaction.ready_clause(collection))


def visible_where(stmt: Select[Any], where: ColumnElement[bool]) -> Select[Any]:
    """:func:`visible`'s rendition and trash rule, over the images *where*
    picks: *where* must hold each collection to its own gate (:func:`gate`)."""
    return stmt.join(
        Rendition,
        (Rendition.image_id == Image.id)
        & (Rendition.size == constants.THUMB_SIZE)
        & (Rendition.source_generation == Image.display_generation),
    ).where(Image.is_deleted.is_(False), where)


async def _accepted_captions(db: Any, image_ids: list[Any]) -> dict[Any, str]:
    """Reviewed (accepted or corrected) captions for ``image_ids``; unreviewed
    and rejected captions are never returned to the public surface."""
    if not image_ids:
        return {}
    stmt = select(PromptResult.image_id, PromptResult.reviewed_data).where(
        PromptResult.step == CAPTION_STEP_ID,
        PromptResult.image_id.in_(image_ids),
        PromptResult.review_status.in_((ReviewStatus.ACCEPTED, ReviewStatus.CORRECTED)),
        PromptResult.reviewed_data.is_not(None),
    )
    out: dict[Any, str] = {}
    for image_id, reviewed in (await db.execute(stmt)).all():
        if isinstance(reviewed, dict):
            text = reviewed.get("caption")
            if isinstance(text, str) and text.strip():
                out[image_id] = text.strip()
    return out


def _item(
    collection: Collection, image: Image, cut: Rendition, alt: str | None
) -> dict[str, Any]:
    return {
        "id": str(image.id),
        "width": image.width,
        "height": image.height,
        "thumb_url": urls.public_rendition_url(collection, image, cut),
        "display_url": urls.public_display_url(collection, image),
        "alt": alt,
    }


async def get_one(db: Any, collection: Collection, image_id: Any) -> dict[str, Any]:
    """One visible image of a public collection, with its accepted caption if any."""
    stmt = visible(select(Image, Rendition), collection).where(Image.id == image_id)
    found = (await db.execute(stmt)).first()
    if found is None:
        raise NotFound("image not found")
    image, cut = found
    captions = await _accepted_captions(db, [image.id])
    return _item(collection, image, cut, captions.get(image.id))


async def page(
    db: Any,
    collection: Collection,
    *,
    limit: int = constants.PAGE_DEFAULT,
    cursor: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), constants.PAGE_MAX))
    stmt = visible(select(Image, Rendition), collection)
    if cursor:
        stmt = stmt.where(cursors.seek(Image.created_at, Image.id, cursor))
    stmt = stmt.order_by(Image.created_at.desc(), Image.id.desc()).limit(limit + 1)
    rows, token = cursors.cut(list((await db.execute(stmt)).all()), limit, last=lambda row: row[0])
    captions = await _accepted_captions(db, [image.id for image, _ in rows])
    return {
        "items": [_item(collection, image, cut, captions.get(image.id)) for image, cut in rows],
        "next_cursor": token,
    }
