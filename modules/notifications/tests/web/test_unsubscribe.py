"""HTTP tests for ``/notifications/unsubscribe/{token}`` (RFC 8058 one-click)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import no_tenant
from sm_notifications.core import constants, tokens
from sm_notifications.core.settings import attach_services
from sm_notifications.core.tenancy import TenancyMode, tenant_scope
from sm_notifications.models import Preference, UserSettings
from sm_notifications.preferences import service as pref_service
from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware

from tests.web.support import as_user, build_app

SECRET = "notifications-test-secret"


def _token(
    *,
    tenant_id: str = "default",
    user_id: str = "u1",
    scope: str = "demo.alpha",
    ttl_seconds: int = constants.UNSUBSCRIBE_TOKEN_TTL_SECONDS,
    age_seconds: int = 0,
) -> str:
    return tokens.sign(
        SECRET,
        tenant_id=tenant_id,
        user_id=user_id,
        scope=scope,
        now=utcnow() - timedelta(seconds=age_seconds),
        ttl_seconds=ttl_seconds,
    )


async def test_get_renders_confirmation_form_without_mutating_state(client, db_state):
    tok = _token(user_id="u1", scope="demo.alpha")
    resp = await client.get(f"{constants.UNSUBSCRIBE_PREFIX}{tok}")
    assert resp.status_code == 200
    assert '<form method="post">' in resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-robots-tag"] == "noindex"
    assert "set-cookie" not in resp.headers

    # Confirm no preference row was written by GET.
    with tenant_scope("default"):
        async with db_state.session_factory() as db:
            rows = (await db.execute(select(Preference))).scalars().all()
            assert rows == []


async def test_post_one_click_turns_off_kind_email_only_without_csrf_or_cookies(
    csrf_client, db_state
):
    tok = _token(user_id="u1", scope="demo.alpha")
    resp = await csrf_client.post(
        f"{constants.UNSUBSCRIBE_PREFIX}{tok}",
        content="List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert resp.status_code == 200
    assert "set-cookie" not in resp.headers

    # Verify via authenticated preferences read: demo.alpha email is off, in_app stays on,
    # and email_mode stays immediate.
    prefs = await csrf_client.get("/api/notifications/preferences", headers=as_user("u1"))
    assert prefs.status_code == 200
    data = prefs.json()
    assert data["email_mode"] == "immediate"
    by_kind = {k["key"]: k["channels"] for k in data["kinds"]}
    assert by_kind["demo.alpha"] == {"in_app": True, "email": False, "push": True}

    # Idempotent second POST succeeds cleanly.
    again = await csrf_client.post(f"{constants.UNSUBSCRIBE_PREFIX}{tok}")
    assert again.status_code == 200


async def test_post_all_kinds_sets_email_mode_off(csrf_client):
    tok = _token(user_id="u2", scope=constants.UNSUBSCRIBE_SCOPE_ALL)
    resp = await csrf_client.post(f"{constants.UNSUBSCRIBE_PREFIX}{tok}")
    assert resp.status_code == 200
    assert "set-cookie" not in resp.headers

    prefs = await csrf_client.get("/api/notifications/preferences", headers=as_user("u2"))
    assert prefs.status_code == 200
    assert prefs.json()["email_mode"] == "off"


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_invalid_and_expired_tokens_return_400_and_410(client, db_state, method):
    bad = await client.request(method, f"{constants.UNSUBSCRIBE_PREFIX}not-a-valid-token")
    assert bad.status_code == 400
    assert "<form" not in bad.text

    expired_tok = _token(user_id="u1", scope="demo.alpha", ttl_seconds=10, age_seconds=60)
    expired = await client.request(method, f"{constants.UNSUBSCRIBE_PREFIX}{expired_tok}")
    assert expired.status_code == 410
    assert "<form" not in expired.text

    with tenant_scope("default"):
        async with db_state.session_factory() as db:
            assert (await db.execute(select(Preference))).scalars().all() == []
            assert (await db.execute(select(UserSettings))).scalars().all() == []


async def test_multi_tenant_host_mismatch_fails_closed_and_apex_uses_token_tenant(db_state):
    app = build_app(db_state)

    class _TenantHost(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if (tid := request.headers.get("X-Host-Tenant")) is not None:
                request.state.tenant_id = tid
                request.state.tenant_source = request.headers.get("X-Tenant-Source", "subdomain")
            return await call_next(request)

    app.add_middleware(_TenantHost)
    app.state.sm.settings.public_base_url = ""
    attach_services(app).tenancy = TenancyMode.MULTI

    members_by_tenant: dict[str, set[str]] = {"org-a": {"u1", "u2"}, "org-b": {"u3"}}

    async def _tenant_members(_db, tenant_id, user_ids):
        members = members_by_tenant.get(tenant_id, set())
        return members if user_ids is None else members & set(user_ids)

    app.state.tenant_members = _tenant_members

    tok_a = _token(tenant_id="org-a", user_id="u1", scope="demo.alpha")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        # Wrong subdomain host fails closed with 400.
        wrong = await http.post(
            f"{constants.UNSUBSCRIBE_PREFIX}{tok_a}",
            headers={"X-Host-Tenant": "org-b", "X-Tenant-Source": "subdomain"},
        )
        assert wrong.status_code == 400

        # Same-tenant subdomain succeeds.
        same = await http.post(
            f"{constants.UNSUBSCRIBE_PREFIX}{tok_a}",
            headers={"X-Host-Tenant": "org-a", "X-Tenant-Source": "subdomain"},
        )
        assert same.status_code == 200

        # Apex with a visitor session bound to org-b still unsubscribes org-a (not org-b).
        tok_a_all = _token(tenant_id="org-a", user_id="u2", scope=constants.UNSUBSCRIBE_SCOPE_ALL)
        apex = await http.post(
            f"{constants.UNSUBSCRIBE_PREFIX}{tok_a_all}",
            headers={"X-Host-Tenant": "org-b", "X-Tenant-Source": "session"},
        )
        assert apex.status_code == 200

    with no_tenant(), tenant_scope("org-a"):
        async with db_state.session_factory() as db:
            prefs = (await db.execute(select(Preference))).scalars().all()
            assert [(p.user_id, p.kind, p.channel, p.enabled) for p in prefs] == [
                ("u1", "demo.alpha", "email", False)
            ]
            us = (await db.execute(select(UserSettings))).scalars().all()
            assert [(u.user_id, u.email_mode) for u in us] == [("u2", "off")]

    with no_tenant(), tenant_scope("org-b"):
        async with db_state.session_factory() as db:
            assert (await db.execute(select(Preference))).scalars().all() == []
            assert (await db.execute(select(UserSettings))).scalars().all() == []


async def test_post_returns_503_on_database_error(client, monkeypatch):
    async def _boom(db, user_id, kind=None):
        raise RuntimeError("db unavailable for u1@example.com")

    monkeypatch.setattr(pref_service, "disable_email", _boom)
    tok = _token(user_id="u1", scope="demo.alpha")
    resp = await client.post(f"{constants.UNSUBSCRIBE_PREFIX}{tok}")
    assert resp.status_code == 503
    assert '<form method="post">' in resp.text


async def test_post_does_not_recreate_rows_for_deleted_user_or_tenant(db_state):
    from simple_module_core.access.user_directory import USER_DIRECTORY_STATE_ATTR
    from sm_notifications.core.teardown import delete_tenant_data, delete_user_data

    app = build_app(db_state)
    app.state.sm.settings.public_base_url = ""
    attach_services(app).tenancy = TenancyMode.MULTI
    members_by_tenant: dict[str, set[str]] = {"org-a": {"u1"}, "org-b": {"u2"}}

    async def _tenant_members(_db, tenant_id, user_ids):
        members = members_by_tenant.get(tenant_id, set())
        return members if user_ids is None else members & set(user_ids)

    app.state.tenant_members = _tenant_members
    tok_user_kind = _token(tenant_id="org-a", user_id="u1", scope="demo.alpha")
    tok_user_all = _token(tenant_id="org-a", user_id="u1", scope=constants.UNSUBSCRIBE_SCOPE_ALL)
    tok_tenant = _token(tenant_id="org-b", user_id="u2", scope=constants.UNSUBSCRIBE_SCOPE_ALL)

    # Delete user u1 and tenant org-b through the existing teardown handlers.
    getattr(app.state, USER_DIRECTORY_STATE_ATTR).deleted.add("u1")
    members_by_tenant.pop("org-b")
    await delete_user_data(db_state.session_factory, "u1")
    with no_tenant():
        await delete_tenant_data(db_state.session_factory, "org-b")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        for tok in (tok_user_kind, tok_user_all, tok_tenant):
            resp = await http.post(f"{constants.UNSUBSCRIBE_PREFIX}{tok}")
            assert resp.status_code == 200

    for tid in ("org-a", "org-b"):
        with no_tenant(), tenant_scope(tid):
            async with db_state.session_factory() as db:
                assert (await db.execute(select(Preference))).scalars().all() == []
                assert (await db.execute(select(UserSettings))).scalars().all() == []


async def test_post_accepts_previous_secret_during_rotation(client, monkeypatch):
    old_tok = tokens.sign("retired-secret", tenant_id="default", user_id="u1", scope="demo.alpha")
    monkeypatch.setenv("SM_SECRET_KEY_PREVIOUS", "retired-secret")
    resp = await client.post(f"{constants.UNSUBSCRIBE_PREFIX}{old_tok}")
    assert resp.status_code == 200

    prefs = await client.get("/api/notifications/preferences", headers=as_user("u1"))
    by_kind = {k["key"]: k["channels"] for k in prefs.json()["kinds"]}
    assert by_kind["demo.alpha"] == {"in_app": True, "email": False, "push": True}
