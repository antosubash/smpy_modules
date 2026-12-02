"""Tests for Keila unsubscribe flow and hourly Keila suppression reconcile."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import constants, crypto
from sm_newsletter.core.suppression import suppress
from sm_newsletter.core.suppression.reconcile import reconcile_async
from sm_newsletter.core.suppression.reconcile_keila import reconcile_keila
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import set_keila_api_key, update_keila_config
from sm_newsletter.models import Campaign, Send, Suppression
from sqlalchemy import select
from tests.support.app import SECRET
from tests.support.unsub_world import ONE_CLICK, Sent, app_with, call, counters

pytestmark = pytest.mark.unbound_tenant

T = "default"
KEILA_URL = "https://keila.example.org"
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


async def _setup_keila(state, tenant: str, api_key: str = "k-secret", sender_id: str = "snd_1"):
    crypto.set_secret_provider(lambda: SECRET)
    with tenant_scope(tenant):
        async with state.session_factory() as db:
            await update_keila_config(
                db, tenant, enabled=True, base_url=KEILA_URL, sender_id=sender_id
            )
            await set_keila_api_key(db, tenant, api_key)
            await finalize_session(db)


async def _sent_keila(state, tenant: str, email: str, contact_id: str) -> Sent:
    with tenant_scope(tenant):
        async with state.session_factory() as db:
            campaign = Campaign(
                name="keila-c",
                list_type_key=constants.KEILA_LIST_KEY,
                subject="Hi",
                status="sent",
                started_at=NOW,
                finished_at=NOW,
                recipient_count=1,
                sent_count=1,
            )
            db.add(campaign)
            await db.flush()
            assert campaign.id is not None
            send = Send(
                campaign_id=campaign.id,
                record_uuid=contact_id,
                email=email,
                status="sent",
                sent_at=NOW,
            )
            db.add(send)
            await finalize_session(db)
            assert send.id is not None
            return Sent(tenant, email, contact_id, campaign.id, send.id)


async def _suppression_rows(state, tenant: str) -> list[Suppression]:
    with tenant_scope(tenant):
        async with state.session_factory() as db:
            stmt = (
                select(Suppression).where(Suppression.tenant_id == tenant).order_by(Suppression.id)
            )
            return list((await db.execute(stmt)).scalars())


async def test_keila_unsubscribe_syncs_and_is_idempotent(monkeypatch):
    app, state, _ = await app_with()
    try:
        await _setup_keila(state, T)
        sent = await _sent_keila(state, T, "ada@example.org", "cnt_42")
        patched: list[tuple[str, dict]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            patched.append((req.url.path, json.loads(req.content)))
            data = {"id": "cnt_42", "email": "ada@example.org", "status": "unsubscribed"}
            return httpx.Response(200, json={"data": data})

        real_cls = KeilaClient
        monkeypatch.setattr(
            "sm_newsletter.web.services.unsubscribe.KeilaClient",
            lambda base_url, api_key: real_cls(
                base_url, api_key, transport=httpx.MockTransport(handler)
            ),
        )

        res1 = await call(app, "POST", sent.token, data=ONE_CLICK)
        assert res1.status_code == 200
        assert patched == [("/api/v1/contacts/cnt_42", {"data": {"status": "unsubscribed"}})]
        (row,) = await _suppression_rows(state, T)
        assert row.reason == constants.REASON_UNSUBSCRIBED
        assert row.source == constants.SOURCE_UNSUBSCRIBE_PAGE
        assert row.list_type_key == constants.KEILA_LIST_KEY
        assert row.keila_contact_id == "cnt_42"
        assert row.keila_synced_at is not None
        assert (await counters(state, sent))["unsubscribe_count"] == 1

        # Repeat click does not double-count unsubscribe_count
        res2 = await call(app, "POST", sent.token, data=ONE_CLICK)
        assert res2.status_code == 200
        assert (await counters(state, sent))["unsubscribe_count"] == 1
    finally:
        await state.engine.dispose()


async def test_keila_unsubscribe_transient_failure_commits_and_returns_200(monkeypatch):
    app, state, _ = await app_with()
    try:
        await _setup_keila(state, T)
        sent = await _sent_keila(state, T, "bob@example.org", "cnt_77")

        real_cls = KeilaClient
        monkeypatch.setattr(
            "sm_newsletter.web.services.unsubscribe.KeilaClient",
            lambda base_url, api_key: real_cls(
                base_url,
                api_key,
                transport=httpx.MockTransport(lambda _: httpx.Response(503)),
            ),
        )

        res = await call(app, "POST", sent.token, data=ONE_CLICK)
        assert res.status_code == 200
        (row,) = await _suppression_rows(state, T)
        assert row.keila_contact_id == "cnt_77"
        assert row.keila_synced_at is None
        assert (await counters(state, sent))["unsubscribe_count"] == 1
    finally:
        await state.engine.dispose()


async def test_reconcile_keila_pushes_pending_pulls_remote_and_isolates_tenants():
    _, state, _ = await app_with()
    try:
        await _setup_keila(state, "tenant-broken", api_key="key-broken")
        await _setup_keila(state, "tenant-ok", api_key="key-ok")

        with tenant_scope("tenant-ok"):
            async with state.session_factory() as db:
                await suppress(
                    db,
                    tenant_id="tenant-ok",
                    email="pending@example.org",
                    reason=constants.REASON_UNSUBSCRIBED,
                    source=constants.SOURCE_UNSUBSCRIBE_PAGE,
                    list_type_key=constants.KEILA_LIST_KEY,
                    now=NOW,
                    keila_contact_id="cnt_pending",
                    keila_synced_at=None,
                )
                await suppress(
                    db,
                    tenant_id="tenant-ok",
                    email="gone@example.org",
                    reason=constants.REASON_UNSUBSCRIBED,
                    source=constants.SOURCE_UNSUBSCRIBE_PAGE,
                    list_type_key=constants.KEILA_LIST_KEY,
                    now=NOW,
                    keila_contact_id="cnt_404",
                    keila_synced_at=None,
                )
                await finalize_session(db)

        patched_ids: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            if req.headers.get("authorization") == "Bearer key-broken":
                return httpx.Response(401)
            if req.method == "PATCH":
                cid = req.url.path.rsplit("/", 1)[-1]
                patched_ids.append(cid)
                if cid == "cnt_404":
                    return httpx.Response(404)
                data = {"id": cid, "email": "pending@example.org", "status": "unsubscribed"}
                return httpx.Response(200, json={"data": data})
            flt = json.loads(req.url.params["filter"])
            if flt == {"status": "unsubscribed"}:
                items = [
                    {"id": "cnt_u1", "email": "remote-unsub@example.org", "status": "unsubscribed"}
                ]
            else:
                items = [{"id": "cnt_b1", "email": "bounced@example.org", "status": "unreachable"}]
            return httpx.Response(
                200, json={"data": items, "meta": {"page": 0, "page_count": 1, "count": len(items)}}
            )

        mock = httpx.MockTransport(handler)
        summary = await reconcile_keila(
            state.session_factory, now=NOW, default_base_url="", http_transport=mock
        )
        assert summary == {"synced": 2, "suppressed": 2, "failed": 1}
        assert sorted(patched_ids) == ["cnt_404", "cnt_pending"]

        rows = await _suppression_rows(state, "tenant-ok")
        by_src = {
            (r.reason, r.source, r.list_type_key, r.keila_synced_at is not None) for r in rows
        }
        assert (
            constants.REASON_UNSUBSCRIBED,
            constants.SOURCE_UNSUBSCRIBE_PAGE,
            "keila",
            True,
        ) in by_src
        assert (
            constants.REASON_UNSUBSCRIBED,
            constants.SOURCE_KEILA_RECONCILE,
            "keila",
            False,
        ) in by_src
        assert (
            constants.REASON_HARD_BOUNCE,
            constants.SOURCE_KEILA_RECONCILE,
            "",
            False,
        ) in by_src

        # Re-running via full reconcile_async is idempotent for tenant-ok
        full = await reconcile_async(
            state.session_factory, now=NOW, default_base_url="", http_transport=mock
        )
        assert full["suppressed"] == 0
        assert full["failed"] == 1  # only tenant-broken
    finally:
        await state.engine.dispose()
