"""Tests for Keila subscriber browse, detail, and admin unsubscribe."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import constants
from sm_newsletter.core.errors import NotFound
from sm_newsletter.core.errors_audience import NotSubscribed, UnknownTag
from sm_newsletter.core.suppression import email_hash, suppress
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import set_keila_api_key, update_keila_config
from sm_newsletter.models import Suppression
from sm_newsletter.subscribers import actions, browse
from sqlalchemy import select
from tests.support.app import build_app

T = "default"
K = constants.KEILA_LIST_KEY
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
BASE_SETTINGS = {
    "transport": "console",
    "physical_address": "1 Main Street",
    "keila_default_base_url": "https://keila.test",
}


def _patch_keila_http(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport = httpx.MockTransport(handler)

    def _client(base_url: str, api_key: str, **kw) -> KeilaClient:
        kw.setdefault("transport", transport)
        return KeilaClient(base_url, api_key, **kw)

    monkeypatch.setattr("sm_newsletter.subscribers.keila.KeilaClient", _client)


async def _enable_keila(state) -> None:
    async with state.session_factory() as db:
        await update_keila_config(db, T, enabled=True, sender_id="ms_1")
        await set_keila_api_key(db, T, "keila-secret-key")
        await finalize_session(db)


async def test_keila_browse_filters_counts_and_suppressed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict | None] = []
    contacts = [
        {
            "id": "c_ada",
            "email": "ada@example.org",
            "first_name": "Ada",
            "last_name": "Lovelace",
            "status": "active",
            "inserted_at": "2026-10-01T10:00:00Z",
        },
        {
            "id": "c_bob",
            "email": "bob@example.org",
            "status": "unreachable",
            "inserted_at": "2026-10-02T10:00:00Z",
        },
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/segments/seg_eu":
            seg = {"id": "seg_eu", "name": "EU", "filter": {"data.region": "eu"}}
            return httpx.Response(200, json={"data": seg})
        if req.url.path == "/api/v1/contacts":
            raw_flt = req.url.params.get("filter")
            flt = json.loads(raw_flt) if raw_flt else None
            seen.append(flt)
            if int(req.url.params["paginate[page_size]"]) == 1 and isinstance(flt, dict):
                counts = {"active": 3, "unsubscribed": 1, "unreachable": 2}
                meta = {"count": counts[flt["status"]], "page": 0, "page_count": 1}
                return httpx.Response(200, json={"data": [], "meta": meta})
            return httpx.Response(
                200, json={"data": contacts, "meta": {"count": 2, "page": 0, "page_count": 1}}
            )
        raise AssertionError(f"unexpected {req.method} {req.url}")

    _patch_keila_http(monkeypatch, handler)
    _app, state = await build_app(settings=BASE_SETTINGS)
    try:
        await _enable_keila(state)
        async with state.session_factory() as db:
            await suppress(
                db,
                tenant_id=T,
                email="bob@example.org",
                reason=constants.REASON_HARD_BOUNCE,
                source=constants.SOURCE_ADMIN,
                now=NOW,
            )
            await finalize_session(db)
            res = await browse.browse(
                db,
                tenant_id=T,
                list_type_key=K,
                roles=[],
                status="bounced",
                q="example",
                tag=None,
                segment_id=None,
                keila_segment_id="seg_eu",
                offset=0,
                limit=25,
                default_base_url="https://keila.test",
            )
            assert res.counts == {"confirmed": 3, "unsubscribed": 1, "bounced": 2}
            assert res.total == 2
            assert [(r.hit.uuid, r.hit.status, r.suppressed) for r in res.rows] == [
                ("c_ada", "confirmed", False),
                ("c_bob", "bounced", True),
            ]
            assert seen[-1] == {
                "data.region": "eu",
                "email": {"$like": "%example%"},
                "status": "unreachable",
            }
    finally:
        await state.engine.dispose()


async def test_keila_detail_and_404(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/contacts/c_ada":
            data = {
                "id": "c_ada",
                "email": "ada@example.org",
                "first_name": "Ada",
                "status": "active",
                "inserted_at": "2026-10-01T10:00:00Z",
            }
            return httpx.Response(200, json={"data": data})
        if req.url.path == "/api/v1/contacts/c_missing":
            return httpx.Response(404, json={"error": "not found"})
        raise AssertionError(f"unexpected {req.url}")

    _patch_keila_http(monkeypatch, handler)
    _app, state = await build_app(settings=BASE_SETTINGS)
    try:
        await _enable_keila(state)
        kw = {
            "tenant_id": T,
            "list_type_key": K,
            "roles": [],
            "default_base_url": "https://keila.test",
        }
        async with state.session_factory() as db:
            found = await browse.detail(db, uuid="c_ada", **kw)
            assert (found.hit.email, found.hit.status, found.records_url) == (
                "ada@example.org",
                "confirmed",
                "",
            )
            assert found.engagement.campaigns_sent == 0
            with pytest.raises(NotFound):
                await browse.detail(db, uuid="c_missing", **kw)
    finally:
        await state.engine.dispose()


async def test_keila_admin_unsubscribe_and_tags_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patched: list[dict] = []
    status_state = {"c_ada": "active"}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/api/v1/contacts/c_ada":
            data = {"id": "c_ada", "email": "ada@example.org", "status": status_state["c_ada"]}
            return httpx.Response(200, json={"data": data})
        if req.method == "PATCH" and req.url.path == "/api/v1/contacts/c_ada":
            body = json.loads(req.content)
            patched.append(body)
            status_state["c_ada"] = body["data"]["status"]
            data = {"id": "c_ada", "email": "ada@example.org", "status": status_state["c_ada"]}
            return httpx.Response(200, json={"data": data})
        raise AssertionError(f"unexpected {req.method} {req.url}")

    _patch_keila_http(monkeypatch, handler)
    app, state = await build_app(settings=BASE_SETTINGS)
    try:
        await _enable_keila(state)
        async with state.session_factory() as db:
            with pytest.raises(UnknownTag):
                await actions.set_subscriber_tags(
                    app,
                    db,
                    tenant_id=T,
                    list_type_key=K,
                    uuid="c_ada",
                    add=["vip"],
                    remove=[],
                    roles=[],
                )
            hit = await actions.unsubscribe_subscriber(
                app, db, tenant_id=T, list_type_key=K, uuid="c_ada", roles=[], now=NOW
            )
            assert hit.status == "unsubscribed"
            assert patched == [{"data": {"status": "unsubscribed"}}]
            row = (
                await db.execute(
                    select(Suppression).where(
                        Suppression.tenant_id == T,
                        Suppression.email_hash == email_hash("ada@example.org"),
                    )
                )
            ).scalar_one()
            assert (row.reason, row.source, row.list_type_key, row.keila_contact_id) == (
                constants.REASON_UNSUBSCRIBED,
                constants.SOURCE_ADMIN,
                K,
                "c_ada",
            )
            assert row.keila_synced_at is not None
            assert row.keila_synced_at.replace(tzinfo=UTC) == NOW
            with pytest.raises(NotSubscribed):
                await actions.unsubscribe_subscriber(
                    app, db, tenant_id=T, list_type_key=K, uuid="c_ada", roles=[], now=NOW
                )
    finally:
        await state.engine.dispose()


async def test_keila_subscribers_api_without_records_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/contacts":
            meta = {"count": 1, "page": 0, "page_count": 1}
            item = {"id": "c_1", "email": "a@example.org", "status": "active"}
            return httpx.Response(200, json={"data": [item], "meta": meta})
        if req.url.path == "/api/v1/contacts/c_1":
            item = {"id": "c_1", "email": "a@example.org", "status": "active"}
            return httpx.Response(200, json={"data": item})
        raise AssertionError(f"unexpected {req.url}")

    _patch_keila_http(monkeypatch, handler)
    app, state = await build_app(settings=BASE_SETTINGS)
    try:
        await _enable_keila(state)
        headers = {"x-perms": constants.PERM_VIEW}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_search = await client.post(
                "/api/newsletter/lists/keila/subscribers/search", json={}, headers=headers
            )
            assert r_search.status_code == 200
            body = r_search.json()
            assert body["records_url"] == "" and body["items"][0]["uuid"] == "c_1"

            r_detail = await client.get(
                "/api/newsletter/lists/keila/subscribers/c_1", headers=headers
            )
            assert r_detail.status_code == 200 and r_detail.json()["records_url"] == ""
    finally:
        await state.engine.dispose()
