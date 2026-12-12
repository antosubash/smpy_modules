"""The notifications app the HTTP tests drive.

Real: the module's own ``register_routes``, the framework's CSRF and principal
dependencies and the test database. Auth is stubbed:

* ``X-Test-User`` is the signed-in user's id (absent: anonymous);
* ``X-Test-Token`` makes the principal a scoped API token.

``GET /token`` hands out the session's CSRF token when ``session=True``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from simple_module_core.access.user_directory import (
    USER_DIRECTORY_STATE_ATTR,
    DirectoryUser,
)
from simple_module_core.runtime.datetimes import utcnow
from simple_module_hosting.auth.csrf import get_csrf_token
from simple_module_hosting.frontend.inertia_deps import get_inertia
from sm_notifications.core.tenancy import configure
from sm_notifications.models import Notification
from sm_notifications.module import NotificationsModule
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

USER_HEADER = "X-Test-User"
TOKEN_HEADER = "X-Test-Token"


def as_user(user_id: str, *, token: bool = False) -> dict[str, str]:
    headers = {USER_HEADER: user_id}
    if token:
        headers[TOKEN_HEADER] = "1"
    return headers


async def seed(sf: Any, user: str, count: int = 1, *, read: int = 0) -> list[uuid.UUID]:
    """``count`` notifications for ``user`` (the first ``read`` of them read), committed."""
    ids: list[uuid.UUID] = []
    async with sf() as db:
        for i in range(count):
            note = Notification(user_id=user, kind="demo.alpha", title=f"{user} #{i}")
            db.add(note)
            ids.append(note.id)
        await db.flush()
        for note_id in ids[:read]:
            (await db.get(Notification, note_id)).read_at = utcnow()  # type: ignore[union-attr]
        await db.commit()
    return ids


class _Auth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if (user_id := request.headers.get(USER_HEADER)) is not None:
            scopes = ["read"] if request.headers.get(TOKEN_HEADER) else None
            request.state.user = SimpleNamespace(id=user_id, roles=[], scopes=scopes)
            request.state.resolved_permissions = set()
        return await call_next(request)


class FakeInertia:
    """Answers a page render with its component and props as JSON."""

    async def render(self, component: str, props: dict[str, Any]) -> JSONResponse:
        return JSONResponse({"component": component, "props": props})


class FakeUserDirectory:
    """In-memory directory used by HTTP tests; defaults to knowing any non-deleted user id."""

    def __init__(self, users: set[str] | None = None) -> None:
        self.users = users
        self.deleted: set[str] = set()

    async def get_many(self, _db: Any, user_ids: Any) -> dict[str, DirectoryUser]:
        out: dict[str, DirectoryUser] = {}
        for uid in user_ids:
            if uid in self.deleted:
                continue
            if self.users is None or uid in self.users:
                out[uid] = DirectoryUser(id=uid, email=f"{uid}@example.com", is_active=True)
        return out


def build_app(db_state: Any, *, session: bool = False) -> FastAPI:
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        db=db_state, settings=SimpleNamespace(secret_key="notifications-test-secret")
    )
    setattr(app.state, USER_DIRECTORY_STATE_ATTR, FakeUserDirectory())
    module = NotificationsModule()
    api = APIRouter(prefix=module.meta.route_prefix)
    views = APIRouter(prefix=module.meta.view_prefix)
    module.register_routes(api, views)
    app.include_router(api)
    app.include_router(views)
    app.dependency_overrides[get_inertia] = FakeInertia

    @app.get("/token")
    async def token(request: Request):
        return {"token": get_csrf_token(request)}

    app.add_middleware(_Auth)
    if session:
        app.add_middleware(SessionMiddleware, secret_key="s")
    configure(app)
    return app
