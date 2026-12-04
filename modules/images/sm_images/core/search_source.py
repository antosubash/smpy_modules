"""Optional ``simple_module_search`` source for Images collections.

Soft-optional: imports from ``sm_search.contracts`` only inside helpers so
Images boots and serves normally when ``simple_module_search`` is absent.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from simple_module_core.access.resources import ACTION_VIEW, ResourcePrincipal
from simple_module_core.eventing.events import EventBus
from sqlalchemy import String, cast, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_images.contracts.events import (
    CollectionDeleted,
    CollectionVisibilityChanged,
    ImageProcessed,
    PromptResultReviewed,
)
from sm_images.core import constants
from sm_images.core.access import POLICY
from sm_images.core.tenancy import tenant_scope
from sm_images.models import Collection, Image, PromptResult, ReviewStatus, Visibility

if TYPE_CHECKING:
    from sm_search.contracts import SearchDocument, SearchSource

logger = logging.getLogger(__name__)

SOURCE_ID = "images"
SOURCE_LABEL = constants.MENU_LABEL
SOURCE_LABEL_KEY = constants.MENU_LABEL_KEY
_REVIEWED_STATES = (ReviewStatus.ACCEPTED, ReviewStatus.CORRECTED)
_MAX_CAPTIONS_PER_COLLECTION = 200


def _extract_reviewed_caption(result: PromptResult) -> str | None:
    if result.review_status not in _REVIEWED_STATES:
        return None
    if isinstance(result.reviewed_data, dict):
        text = result.reviewed_data.get("caption")
        if isinstance(text, str) and text.strip():
            return text.strip()
    if isinstance(result.result_data, dict):
        text = result.result_data.get("caption")
        if isinstance(text, str) and text.strip():
            return text.strip()
    if isinstance(result.result_text, str) and result.result_text.strip():
        return result.result_text.strip()
    return None


async def _reviewed_captions_for_collections(
    db: AsyncSession, tenant_id: str, collection_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    if not collection_ids:
        return {}
    stmt = (
        select(col(Image.collection_id), PromptResult)
        .join(Image, col(Image.id) == col(PromptResult.image_id))
        .where(
            col(Image.collection_id).in_(list(collection_ids)),
            col(Image.is_deleted).is_(False),
            col(Image.tenant_id) == tenant_id,
            col(PromptResult.tenant_id) == tenant_id,
            col(PromptResult.review_status).in_(_REVIEWED_STATES),
        )
        .order_by(col(PromptResult.id).asc())
    )
    rows = (await db.execute(stmt)).all()
    grouped: dict[uuid.UUID, list[str]] = {}
    for cid, result in rows:
        caption = _extract_reviewed_caption(result)
        if not caption:
            continue
        bucket = grouped.setdefault(cid, [])
        if len(bucket) < _MAX_CAPTIONS_PER_COLLECTION:
            bucket.append(caption)
    return grouped


def collection_to_document(
    collection: Collection, captions: Sequence[str] = ()
) -> SearchDocument:
    """Convert a non-deleted :class:`Collection` into a zero-PII :class:`SearchDocument`."""
    from sm_search.contracts import SearchDocument

    is_public = collection.visibility == Visibility.PUBLIC and not collection.is_deleted
    visibility = (
        "public"
        if is_public
        else ("internal" if collection.visibility == Visibility.INTERNAL else "private")
    )
    body_parts: list[str] = []
    if collection.description and collection.description.strip():
        body_parts.append(collection.description.strip())
    body_parts.extend(c.strip() for c in captions if c and c.strip())
    return SearchDocument(
        source_id=SOURCE_ID,
        doc_id=str(collection.id),
        tenant_id=collection.tenant_id or "",
        locale="",
        title=(collection.name or "").strip(),
        summary=(collection.description or "").strip(),
        body="\n".join(body_parts).strip(),
        url=f"{constants.PUBLIC_COLLECTION_PREFIX}{collection.slug}" if is_public else "",
        admin_url=f"{constants.VIEW_PREFIX}/{collection.id}",
        visibility=visibility,
        is_published=is_public,
        index_in_search=True,
        owner_id=None,
        facets={"visibility": collection.visibility.value},
        sort_date=collection.updated_at or collection.created_at,
        embeddable=is_public,
    )


async def iter_collection_documents(
    db: AsyncSession, tenant_id: str
) -> AsyncIterator[SearchDocument]:
    """Stream all non-deleted collections for ``tenant_id``."""
    stmt = (
        select(Collection)
        .where(col(Collection.is_deleted).is_(False), col(Collection.tenant_id) == tenant_id)
        .order_by(col(Collection.created_at).asc())
    )
    with tenant_scope(tenant_id):
        rows = list((await db.execute(stmt)).scalars().all())
        captions = await _reviewed_captions_for_collections(db, tenant_id, [c.id for c in rows])
    for coll in rows:
        yield collection_to_document(coll, captions.get(coll.id, ()))


async def get_collection_documents(
    db: AsyncSession, tenant_id: str, doc_id: str
) -> list[SearchDocument]:
    """Return the current :class:`SearchDocument` for ``doc_id`` or ``[]`` if deleted/absent."""
    try:
        cid = uuid.UUID(doc_id)
    except ValueError:
        return []
    stmt = select(Collection).where(
        col(Collection.id) == cid,
        col(Collection.is_deleted).is_(False),
        col(Collection.tenant_id) == tenant_id,
    )
    with tenant_scope(tenant_id):
        coll = (await db.execute(stmt)).scalars().first()
        if coll is None:
            return []
        captions = await _reviewed_captions_for_collections(db, tenant_id, [coll.id])
    return [collection_to_document(coll, captions.get(coll.id, ()))]


def _to_resource_principal(principal: Any) -> ResourcePrincipal:
    if isinstance(principal, ResourcePrincipal):
        return principal
    uid = getattr(principal, "user_id", None) or getattr(principal, "id", None)
    user_id = str(uid).strip() if uid is not None and str(uid).strip() else None
    raw_perms = getattr(principal, "permissions", None) or ()
    return ResourcePrincipal(user_id=user_id, permissions=frozenset(str(p) for p in raw_perms))


def collection_sql_visibility_filter(principal: Any, doc_model: Any) -> Any:
    """Enforce ``sm_images.core.access.POLICY`` in SQL so private collections never leak."""
    who = _to_resource_principal(principal)
    normalized_cid = func.replace(cast(col(Collection.id), String), "-", "")
    visible_ids = POLICY.filter(
        who,
        ACTION_VIEW,
        select(normalized_cid).where(col(Collection.is_deleted).is_(False)),
    )
    return func.replace(col(doc_model.doc_id), "-", "").in_(visible_ids)


def build_search_source() -> SearchSource:
    """Build the Images :class:`SearchSource` descriptor."""
    from sm_search.contracts import SearchSource

    perms = (constants.PERM_VIEW, constants.PERM_MANAGE)
    return SearchSource(
        id=SOURCE_ID,
        label=SOURCE_LABEL,
        label_key=SOURCE_LABEL_KEY,
        searchable_fields=("title", "summary", "body"),
        filterable_fields=("visibility",),
        sortable_fields=("relevance", "sort_date", "title"),
        read_permissions=perms,
        draft_permissions=perms,
        iter_documents=iter_collection_documents,
        get_document=get_collection_documents,
        sql_visibility_filter=collection_sql_visibility_filter,
    )


def register_search_source_if_installed(app: FastAPI) -> None:
    """Register the Images search source when ``simple_module_search`` is installed."""
    try:
        from sm_search.contracts import register_search_source
    except ImportError:
        return
    register_search_source(app, build_search_source(), replace=True)


async def enqueue_collection_upsert(db: AsyncSession, collection: Collection) -> None:
    """Queue a search outbox upsert (or delete if deleted) when search is installed."""
    if not collection.tenant_id:
        return
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    if collection.is_deleted:
        await enqueue_delete(db, collection.tenant_id, SOURCE_ID, str(collection.id))
    else:
        await enqueue_upsert(db, collection.tenant_id, SOURCE_ID, str(collection.id))


async def _enqueue_from_event(
    app: FastAPI, tenant_id: str, collection_id: str, *, delete: bool
) -> None:
    try:
        from sm_search.contracts import enqueue_delete, enqueue_upsert
    except ImportError:
        return
    db_holder = getattr(getattr(app.state, "sm", None), "db", None)
    factory = getattr(db_holder, "session_factory", None)
    if factory is None:
        return
    try:
        async with factory() as db:
            if delete:
                await enqueue_delete(db, tenant_id, SOURCE_ID, collection_id)
            else:
                await enqueue_upsert(db, tenant_id, SOURCE_ID, collection_id)
            await db.commit()
    except Exception as exc:
        logger.warning("images.search: failed to enqueue %s (%s)", collection_id, exc)


def register_search_event_handlers(bus: EventBus, app: FastAPI | None) -> None:
    """Subscribe to collection/image domain events to keep the search outbox in sync."""
    if app is None:
        return

    async def _on_upsert(
        event: CollectionVisibilityChanged | ImageProcessed | PromptResultReviewed,
    ) -> None:
        await _enqueue_from_event(app, event.tenant_id, event.collection_id, delete=False)

    async def _on_delete(event: CollectionDeleted) -> None:
        await _enqueue_from_event(app, event.tenant_id, event.collection_id, delete=True)

    bus.subscribe(CollectionVisibilityChanged, _on_upsert)
    bus.subscribe(ImageProcessed, _on_upsert)
    bus.subscribe(PromptResultReviewed, _on_upsert)
    bus.subscribe(CollectionDeleted, _on_delete)
