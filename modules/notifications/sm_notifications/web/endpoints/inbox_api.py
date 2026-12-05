"""The inbox JSON API: list, unread count, mark read. Writes need CSRF (see ``module``)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from simple_module_db.engine.deps import get_db
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications import live
from sm_notifications.core import constants
from sm_notifications.inbox import actions, queries
from sm_notifications.web.endpoints.deps import Tenant, UserId

router = APIRouter()
write_router = APIRouter()


async def page(db: AsyncSession, user_id: str, unread: bool, cursor: str | None) -> dict[str, Any]:
    try:
        return await queries.list_page(db, user_id, unread=unread, cursor=cursor)
    except queries.InvalidCursorError as exc:
        raise HTTPException(status_code=422, detail="invalid cursor") from exc


async def list_notifications(
    tenant: Tenant,
    user_id: UserId,
    unread: bool = False,
    cursor: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """``GET /api/notifications``; ``module.register_routes`` adds it at the empty path."""
    return await page(db, user_id, unread, cursor)


@router.get("/unread-count")
async def unread_count(
    tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> dict[str, int]:
    return {"unread": await queries.unread(db, user_id)}


@write_router.post("/read-all")
async def read_all(
    tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> dict[str, int]:
    updated = await actions.mark_all_read(db, user_id)
    if updated:
        live.after_commit(db, [user_id])
    return {"updated": updated}


@write_router.post("/{note_id}/read", status_code=204)
async def read_one(
    note_id: str, tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> Response:
    try:
        parsed = uuid.UUID(note_id)
    except ValueError:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL) from None
    changed = await actions.mark_read(db, user_id, parsed)
    if changed is None:
        raise HTTPException(status_code=404, detail=constants.NOT_FOUND_DETAIL)
    if changed:
        live.after_commit(db, [user_id])
    return Response(status_code=204)
