"""Admin JSON API tests: CRUD, secret-once, rotate, test, deliveries, RBAC, CSRF, tenancy."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Request
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.csrf import get_csrf_token
from sm_webhooks.core import constants, tenancy
from sm_webhooks.core.settings import WebhooksServices, WebhooksSettings
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint
from sm_webhooks.module import WebhooksModule
from starlette.middleware.sessions import SessionMiddleware


def _build_app(
    db_state,
    *,
    permissions: set[str] | None,
    authenticated: bool = True,
    tenant_id: str | None = None,
    multi_tenant: bool = False,
    with_session: bool = False,
) -> FastAPI:
    app = FastAPI()
    app.state.sm = SimpleNamespace(db=db_state)
    app.state.sm_webhooks = WebhooksServices(
        settings=WebhooksSettings(),
        tenancy=tenancy.TenancyMode.MULTI if multi_tenant else tenancy.TenancyMode.SINGLE,
    )

    @app.middleware("http")
    async def _inject_auth(request: Request, call_next):
        if authenticated:
            request.state.user = SimpleNamespace(id="user-1", roles=["admin"])
            request.state.resolved_permissions = set(permissions or set())
        else:
            request.state.user = None
            request.state.resolved_permissions = set()
        if tenant_id is not None:
            request.state.tenant_id = tenant_id
        return await call_next(request)

    if with_session:
        app.add_middleware(SessionMiddleware, secret_key="test-session-secret")

        @app.get("/csrf-token")
        async def _csrf_token(request: Request) -> dict[str, str]:
            return {"token": get_csrf_token(request)}

    async def _override_db():
        async with db_state.session_factory() as session:
            yield session
            await finalize_session(session)

    app.dependency_overrides[get_db] = _override_db
    api_router = APIRouter(prefix=constants.ROUTE_PREFIX_API)
    view_router = APIRouter()
    mod = WebhooksModule()
    mod.register_exception_handlers(app)
    mod.register_routes(api_router, view_router)
    app.include_router(api_router)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def _public_dns(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.mark.unbound_tenant
async def test_crud_rotate_test_and_redeliver_flow(db_state):
    app = _build_app(
        db_state,
        permissions={constants.PERM_VIEW, constants.PERM_MANAGE},
        with_session=True,
    )
    with (
        patch("sm_webhooks.delivery.url_safety._default_resolver", side_effect=_public_dns),
        patch("sm_webhooks.contracts.emit.kick_after_commit"),
        patch("sm_webhooks.web.services.deliveries.kick_after_commit"),
    ):
        async with _client(app) as client:
            token = (await client.get("/csrf-token")).json()["token"]
            csrf = {"X-CSRF-Token": token}

            # Create returns secret once.
            created = await client.post(
                "/api/webhooks/endpoints",
                json={
                    "name": "Orders Hook",
                    "url": "https://hooks.example.com/orders",
                    "events": ["webhooks.test"],
                },
                headers=csrf,
            )
            assert created.status_code == 201
            body = created.json()
            assert body["signing_secret"].startswith(constants.SECRET_PREFIX)
            ep_id = body["id"]

            # List never leaks signing_secret.
            listed = await client.get("/api/webhooks/endpoints")
            assert listed.status_code == 200
            assert len(listed.json()) == 1
            assert "signing_secret" not in listed.json()[0]

            patched = await client.patch(
                f"/api/webhooks/endpoints/{ep_id}",
                json={"name": "Orders Hook v2"},
                headers=csrf,
            )
            assert patched.status_code == 200
            assert patched.json()["name"] == "Orders Hook v2"

            # Rotate secret returns new secret once and activates grace window.
            rotated = await client.post(
                f"/api/webhooks/endpoints/{ep_id}/rotate-secret", headers=csrf
            )
            assert rotated.status_code == 200
            assert rotated.json()["signing_secret"] != body["signing_secret"]
            assert rotated.json()["previous_secret_expires_at"] is not None

            # Send test event creates a delivery.
            test_res = await client.post(f"/api/webhooks/endpoints/{ep_id}/test", headers=csrf)
            assert test_res.status_code == 200
            delivery_id = test_res.json()["delivery_id"]

            # Delivery list & detail.
            dels = await client.get(f"/api/webhooks/deliveries?endpoint_id={ep_id}")
            assert dels.status_code == 200
            assert dels.json()["total"] == 1
            detail = await client.get(f"/api/webhooks/deliveries/{delivery_id}")
            assert detail.status_code == 200
            assert detail.json()["payload"]["event"] == constants.EVENT_TEST

            # Pending delivery cannot be redelivered (409).
            conflict = await client.post(
                f"/api/webhooks/deliveries/{delivery_id}/redeliver", headers=csrf
            )
            assert conflict.status_code == 409

            # Mark delivery dead, then redeliver succeeds.
            with tenancy.tenant_scope("default"):
                async with db_state.session_factory() as s:
                    row = await s.get(WebhookDelivery, uuid.UUID(delivery_id))
                    assert row is not None
                    row.status = constants.STATUS_DEAD
                    row.attempts = 5
                    await finalize_session(s)

            redel = await client.post(
                f"/api/webhooks/deliveries/{delivery_id}/redeliver", headers=csrf
            )
            assert redel.status_code == 200
            assert redel.json()["status"] == constants.STATUS_PENDING
            assert redel.json()["attempts"] == 0

            # Delete endpoint cascades.
            deleted = await client.delete(f"/api/webhooks/endpoints/{ep_id}", headers=csrf)
            assert deleted.status_code == 204


@pytest.mark.unbound_tenant
async def test_permissions_csrf_and_auth_enforcement(db_state):
    # Unauthenticated -> 401.
    anon_app = _build_app(db_state, permissions=set(), authenticated=False)
    async with _client(anon_app) as client:
        assert (await client.get("/api/webhooks/endpoints")).status_code == 401

    # View-only can GET but gets 403 on writes.
    view_app = _build_app(db_state, permissions={constants.PERM_VIEW})
    async with _client(view_app) as client:
        assert (await client.get("/api/webhooks/endpoints")).status_code == 200
        assert (await client.get("/api/webhooks/events")).status_code == 200
        res = await client.post(
            "/api/webhooks/endpoints",
            json={"name": "X", "url": "https://hooks.example.com/x", "events": ["webhooks.test"]},
        )
        assert res.status_code == 403

    # Missing CSRF token on write with session mounted -> 403.
    manage_app = _build_app(db_state, permissions={constants.PERM_MANAGE}, with_session=True)
    async with _client(manage_app) as client:
        await client.get("/csrf-token")
        res = await client.post(
            "/api/webhooks/endpoints",
            json={"name": "X", "url": "https://hooks.example.com/x", "events": ["webhooks.test"]},
        )
        assert res.status_code == 403


@pytest.mark.unbound_tenant
async def test_multi_tenant_isolation(db_state):
    now = utcnow()
    with tenancy.tenant_scope("tenant-a"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="Tenant A Hook",
                url="https://hooks.example.com/a",
                events=["webhooks.test"],
                signing_secret="enc:v2:dummy",
                created_at=now,
                updated_at=now,
            )
            s.add(ep)
            await finalize_session(s)
            ep_a_id = str(ep.id)

    app_b = _build_app(
        db_state,
        permissions={constants.PERM_VIEW, constants.PERM_MANAGE},
        tenant_id="tenant-b",
        multi_tenant=True,
    )
    async with _client(app_b) as client:
        listed = await client.get("/api/webhooks/endpoints")
        assert listed.status_code == 200
        assert listed.json() == []
        # Tenant B cannot mutate or delete Tenant A's endpoint.
        assert (await client.delete(f"/api/webhooks/endpoints/{ep_a_id}")).status_code == 404
