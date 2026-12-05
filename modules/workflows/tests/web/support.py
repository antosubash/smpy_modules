"""The workflows app the HTTP tests drive.

Real where it matters: the module's own ``register_routes``, the framework's
permission, CSRF and principal dependencies, a real Inertia adapter and the
test database. Only auth is stubbed:

* ``X-Test-User`` is the signed-in user's id (absent: anonymous);
* ``X-Test-Perms`` (comma separated) is the resolved permission set;
* ``X-Test-Roles`` (comma separated) is the user's role names.

``GET /token`` hands out the session's CSRF token when ``session=True``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.templating import Jinja2Templates
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_hosting.auth.csrf import get_csrf_token
from simple_module_inertia import InertiaConfig, inertia_dependency_factory
from sm_workflows.core import constants as c
from sm_workflows.core.tenancy import configure
from sm_workflows.engine import tokens
from sm_workflows.module import WorkflowsModule
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

USER_HEADER = "X-Test-User"
PERMS_HEADER = "X-Test-Perms"
ROLES_HEADER = "X-Test-Roles"
INERTIA = {"X-Inertia": "true", "X-Inertia-Version": "test"}


def as_user(user_id: str, *perms: str, roles: tuple[str, ...] = ()) -> dict[str, str]:
    """Headers that make a request come from ``user_id`` holding exactly ``perms``."""
    return {USER_HEADER: user_id, PERMS_HEADER: ",".join(perms), ROLES_HEADER: ",".join(roles)}


def principal(user_id: str, *perms: str, roles: tuple[str, ...] = ()) -> ResourcePrincipal:
    """The framework principal for ``user_id`` (for the props builders, no HTTP)."""
    return ResourcePrincipal(
        user_id=user_id, permissions=frozenset(perms), roles=frozenset(roles), tenant_id="default"
    )


VIEWER = as_user("viewer-1", c.PERM_VIEW, roles=("editor",))
ADMIN = as_user("admin-1", c.PERM_VIEW, c.PERM_MANAGE, c.PERM_RESUME, roles=("admin",))
# Holds ``workflows.resume`` but not the ``admin`` role a bound wait asks for.
RESUMER = as_user("resumer-1", c.PERM_VIEW, c.PERM_RESUME, roles=("editor",))


class _Auth(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if (user_id := request.headers.get(USER_HEADER)) is not None:
            roles = [r for r in request.headers.get(ROLES_HEADER, "").split(",") if r]
            request.state.user = SimpleNamespace(id=user_id, roles=roles)
            perms = request.headers.get(PERMS_HEADER, "")
            request.state.resolved_permissions = {p for p in perms.split(",") if p}
        return await call_next(request)


def build_app(db_state: Any, *, session: bool = False) -> FastAPI:
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        db=db_state, settings=SimpleNamespace(secret_key="workflows-test-secret")
    )
    module = WorkflowsModule()
    api = APIRouter(prefix=module.meta.route_prefix)
    views = APIRouter(prefix=module.meta.view_prefix)
    module.register_routes(api, views)
    app.include_router(api)
    app.include_router(views)
    app.state.inertia_dependency = inertia_dependency_factory(
        InertiaConfig(templates=Jinja2Templates(directory="."), version="test")
    )

    @app.get("/token")
    async def token(request: Request):
        return {"token": get_csrf_token(request)}

    app.add_middleware(_Auth)
    if session:
        app.add_middleware(SessionMiddleware, secret_key="s")
    configure(app)
    return app


async def raw_token(sf: Any, run_id: str, name: str = "approve") -> str:
    """The raw string of wait ``name``'s token (recomputed from its stored nonce)."""
    async with sf() as db:
        row = await tokens.get_token(db, run_id, name)
    assert row is not None
    return tokens.mint(run_id, name, row.nonce)
