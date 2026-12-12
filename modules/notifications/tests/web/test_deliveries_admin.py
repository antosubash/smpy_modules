"""Admin delivery dashboard page, JSON API, retry endpoint, permissions, and tenancy."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from simple_module_core.runtime.datetimes import utcnow
from sm_notifications.core import constants as c
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.delivery import dashboard as dashboard_mod
from sm_notifications.models import Delivery, Notification

from tests.web.support import as_user, build_app

VIEWER = as_user("op-view", perms=[c.PERM_VIEW])
MANAGER = as_user("op-manage", perms=[c.PERM_MANAGE])
UNPRIV = as_user("plain-user")


async def _add_delivery(
    sf,
    *,
    status: str,
    error_code: str | None = None,
    attempts: int = 0,
    kind: str = "demo.alpha",
    offset_minutes: int = 0,
    at: datetime | None = None,
    tenant: str = "default",
    title: str = "Secret user title",
) -> uuid.UUID:
    ts = at if at is not None else utcnow() + timedelta(minutes=offset_minutes)
    with tenant_scope(tenant):
        async with sf() as db:
            note = Notification(
                user_id="u-secret",
                kind=kind,
                title=title,
                body="Private body content",
                created_at=ts,
            )
            db.add(note)
            await db.flush()
            delivery = Delivery(
                notification_id=note.id,
                user_id="u-secret",
                channel=c.CHANNEL_EMAIL,
                status=status,
                attempts=attempts,
                next_attempt_at=ts,
                error_code=error_code,
            )
            db.add(delivery)
            await db.commit()
            return delivery.id


async def test_dashboard_counts_skipped_reasons_and_recent_failures(client, sf):
    await _add_delivery(sf, status=c.STATUS_PENDING)
    await _add_delivery(sf, status=c.STATUS_DIGEST)
    await _add_delivery(sf, status=c.STATUS_SENT)
    await _add_delivery(sf, status=c.STATUS_SENT)
    await _add_delivery(sf, status=c.STATUS_SKIPPED, error_code=c.ERR_EMAIL_OFF)
    await _add_delivery(sf, status=c.STATUS_SKIPPED, error_code=c.ERR_EMAIL_OFF)
    await _add_delivery(sf, status=c.STATUS_SKIPPED, error_code=c.ERR_NO_EMAIL)
    older_fail = await _add_delivery(
        sf,
        status=c.STATUS_FAILED,
        error_code=c.ERR_SEND_TIMEOUT,
        attempts=5,
        kind="demo.alpha",
        offset_minutes=-10,
    )
    newer_fail = await _add_delivery(
        sf,
        status=c.STATUS_FAILED,
        error_code=c.ERR_SEND_FAILED,
        attempts=5,
        kind="other.beta",
        offset_minutes=-1,
    )

    res = await client.get(c.ADMIN_DELIVERIES_URL, headers=VIEWER)
    assert res.status_code == 200
    payload = res.json()
    assert payload["component"] == c.PAGE_DELIVERIES
    props = payload["props"]
    assert props["can_retry"] is False
    assert props["counts"] == {
        "pending": 1,
        "digest": 1,
        "sent": 2,
        "failed": 2,
        "skipped": 3,
    }
    assert props["skipped_reasons"] == [
        {"reason": c.ERR_EMAIL_OFF, "count": 2},
        {"reason": c.ERR_NO_EMAIL, "count": 1},
    ]
    failures = props["recent_failures"]
    assert [f["id"] for f in failures] == [str(newer_fail), str(older_fail)]
    assert failures[0]["kind"] == "other.beta"
    assert failures[0]["error_code"] == c.ERR_SEND_FAILED
    assert failures[0]["attempts"] == 5
    # No PII or notification body/title leaked on the operator dashboard.
    raw = str(props)
    assert "Secret user title" not in raw
    assert "Private body content" not in raw
    assert "u-secret" not in raw


async def test_dashboard_api_and_permissions(client, sf):
    fail_id = await _add_delivery(
        sf, status=c.STATUS_FAILED, error_code=c.ERR_SEND_FAILED, attempts=5
    )
    retry_url = f"/api/notifications/admin/deliveries/{fail_id}/retry"

    # Anonymous -> 401
    assert (await client.get(c.ADMIN_DELIVERIES_URL)).status_code == 401
    assert (await client.get("/api/notifications/admin/deliveries")).status_code == 401
    assert (await client.post(retry_url)).status_code == 401

    # Unprivileged -> 403
    assert (await client.get(c.ADMIN_DELIVERIES_URL, headers=UNPRIV)).status_code == 403
    assert (
        await client.get("/api/notifications/admin/deliveries", headers=UNPRIV)
    ).status_code == 403
    assert (await client.post(retry_url, headers=UNPRIV)).status_code == 403

    # Viewer -> read-only (can_retry=False, retry POST -> 403)
    view_res = await client.get("/api/notifications/admin/deliveries", headers=VIEWER)
    assert view_res.status_code == 200
    assert view_res.json()["can_retry"] is False
    assert (await client.post(retry_url, headers=VIEWER)).status_code == 403

    # Manager -> can_retry=True
    mgr_res = await client.get(c.ADMIN_DELIVERIES_URL, headers=MANAGER)
    assert mgr_res.status_code == 200
    assert mgr_res.json()["props"]["can_retry"] is True


async def test_retry_resets_failed_row_and_kicks_after_commit(client, sf, monkeypatch):
    kicked: list[object] = []

    def fake_kick(db):
        kicked.append(db)

    monkeypatch.setattr(dashboard_mod, "kick_after_commit", fake_kick)

    fail_id = await _add_delivery(
        sf,
        status=c.STATUS_FAILED,
        error_code=c.ERR_SEND_TIMEOUT,
        attempts=5,
        offset_minutes=-30,
    )
    before = utcnow()
    res = await client.post(f"/api/notifications/admin/deliveries/{fail_id}/retry", headers=MANAGER)
    assert res.status_code == 200
    assert res.json() == {"id": str(fail_id), "status": c.STATUS_PENDING}
    assert len(kicked) == 1

    async with sf() as db:
        row = await db.get(Delivery, fail_id)
        assert row is not None
        assert row.status == c.STATUS_PENDING
        assert row.attempts == 0
        assert row.error_code is None
        assert row.next_attempt_at >= before - timedelta(seconds=2)


@pytest.mark.parametrize(
    "status",
    [c.STATUS_PENDING, c.STATUS_DIGEST, c.STATUS_SENT, c.STATUS_SKIPPED],
)
async def test_retry_rejects_non_failed_rows_with_409(client, sf, status):
    row_id = await _add_delivery(sf, status=status)
    res = await client.post(f"/api/notifications/admin/deliveries/{row_id}/retry", headers=MANAGER)
    assert res.status_code == 409


async def test_retry_unknown_or_bad_id_returns_404(client):
    assert (
        await client.post("/api/notifications/admin/deliveries/not-a-uuid/retry", headers=MANAGER)
    ).status_code == 404
    missing = f"/api/notifications/admin/deliveries/{uuid.uuid4()}/retry"
    assert (await client.post(missing, headers=MANAGER)).status_code == 404


async def test_retry_requires_csrf_with_session(csrf_client, sf, monkeypatch):
    monkeypatch.setattr(dashboard_mod, "kick_after_commit", lambda db: None)
    fail_id = await _add_delivery(
        sf, status=c.STATUS_FAILED, error_code=c.ERR_SEND_FAILED, attempts=5
    )
    url = f"/api/notifications/admin/deliveries/{fail_id}/retry"
    assert (await csrf_client.post(url, headers=MANAGER)).status_code == 403
    token = (await csrf_client.get("/token", headers=MANAGER)).json()["token"]
    res = await csrf_client.post(url, headers={**MANAGER, "X-CSRF-Token": token})
    assert res.status_code == 200


@pytest.mark.unbound_tenant
async def test_dashboard_and_retry_are_tenant_isolated(db_state, sf, monkeypatch):
    monkeypatch.setattr(dashboard_mod, "kick_after_commit", lambda db: None)
    fail_a = await _add_delivery(
        sf, status=c.STATUS_FAILED, error_code=c.ERR_SEND_FAILED, attempts=5, tenant="tenant-a"
    )
    await _add_delivery(sf, status=c.STATUS_SENT, tenant="tenant-b")

    app = build_app(db_state, multi_tenant=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        headers_b = as_user("op-b", perms=[c.PERM_MANAGE], tenant="tenant-b")
        res = await http.get("/api/notifications/admin/deliveries", headers=headers_b)
        assert res.status_code == 200
        body = res.json()
        assert body["counts"]["sent"] == 1
        assert body["counts"]["failed"] == 0
        assert body["recent_failures"] == []

        # Tenant B cannot retry tenant A's failed delivery.
        retry_res = await http.post(
            f"/api/notifications/admin/deliveries/{fail_a}/retry", headers=headers_b
        )
        assert retry_res.status_code == 404


async def test_dashboard_caps_recent_failures_at_limit_and_orders_deterministically(client, sf):
    """51 failures -> aggregate count 51, 50 rows returned, oldest excluded, ties deterministic."""
    base = utcnow().replace(microsecond=0)
    oldest = await _add_delivery(
        sf,
        status=c.STATUS_FAILED,
        error_code=c.ERR_SEND_FAILED,
        attempts=5,
        at=base - timedelta(minutes=100),
    )
    tied_at = base - timedelta(minutes=5)
    tied = [
        await _add_delivery(
            sf,
            status=c.STATUS_FAILED,
            error_code=c.ERR_SEND_FAILED,
            attempts=5,
            at=tied_at,
        )
        for _ in range(50)
    ]
    res = await client.get("/api/notifications/admin/deliveries", headers=VIEWER)
    assert res.status_code == 200
    body = res.json()
    assert body["counts"]["failed"] == 51
    failures = body["recent_failures"]
    assert len(failures) == c.DASHBOARD_FAILURE_LIMIT == 50
    returned_ids = [f["id"] for f in failures]
    assert str(oldest) not in returned_ids
    assert returned_ids == sorted((str(i) for i in tied), reverse=True)
