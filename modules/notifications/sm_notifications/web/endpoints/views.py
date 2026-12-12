"""The Inertia pages: the inbox and the preferences form."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from simple_module_db.engine.deps import get_db
from simple_module_hosting.frontend.inertia_deps import InertiaDep
from simple_module_inertia import InertiaResponse
from sqlalchemy.ext.asyncio import AsyncSession

from sm_notifications.core import constants
from sm_notifications.inbox import queries
from sm_notifications.web.endpoints.deps import Tenant, UserId
from sm_notifications.web.endpoints.inbox_api import page

router = APIRouter()


@router.get("/", response_model=None)
async def inbox_page(
    inertia: InertiaDep, tenant: Tenant, user_id: UserId, db: AsyncSession = Depends(get_db)
) -> InertiaResponse:
    props = {
        "notifications": await page(db, user_id, False, None),
        "unread": await queries.unread(db, user_id),
        "user_id": user_id,
    }
    return await inertia.render(constants.PAGE_INBOX, props)


_SW_SCRIPT = """\
self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    payload = { title: event.data ? event.data.text() : "" };
  }
  const title = payload.title || "Notification";
  const options = {
    body: payload.body || undefined,
    tag: payload.id || undefined,
    data: { link: payload.link || "/notifications" },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const link = (event.notification.data && event.notification.data.link) || "/notifications";
  event.waitUntil(self.clients.openWindow(link));
});
"""


@router.get("/preferences", response_model=None)
async def preferences_page(inertia: InertiaDep, tenant: Tenant, user_id: UserId) -> InertiaResponse:
    return await inertia.render(constants.PAGE_PREFERENCES, {})


@router.get(constants.PUSH_SW_PATH, include_in_schema=False)
async def push_service_worker() -> Response:
    return Response(
        content=_SW_SCRIPT,
        media_type="application/javascript; charset=utf-8",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache",
        },
    )
