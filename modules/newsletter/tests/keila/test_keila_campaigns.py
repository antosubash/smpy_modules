"""Tests for Keila campaigns, audiences, scheduling, and test sends."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
from simple_module_db import finalize_session
from sm_newsletter.campaigns import access, audience, drafts, lifecycle, test_send
from sm_newsletter.core import constants
from sm_newsletter.core.errors import (
    HttpsRequired,
    KeilaNotConfigured,
    NotFound,
    SenderNotConfigured,
)
from sm_newsletter.core.errors_audience import InvalidAudience, UnknownSegment
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import set_keila_api_key, update_keila_config
from sm_newsletter.models import CampaignRender, KeilaConfig
from sm_newsletter.web.schemas.campaigns import CampaignCreate, CampaignPatch
from sqlalchemy import select, update
from tests.support.app import build_app
from tests.support.records_seed import seed_list

T = "default"
K = constants.KEILA_LIST_KEY
NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
BODY = [{"type": "Divider", "props": {"id": "a"}}]
BASE_SETTINGS = {
    "transport": "console",
    "physical_address": "1 Main Street, Springfield",
    "keila_default_base_url": "https://keila.test",
    "daily_limit": 100,
    "per_minute_limit": 100,
}


def _patch_keila_http(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport = httpx.MockTransport(handler)

    def _client(base_url: str, api_key: str, **kw) -> KeilaClient:
        if kw.get("transport") is None:
            kw["transport"] = transport
        return KeilaClient(base_url, api_key, **kw)

    monkeypatch.setattr("sm_newsletter.campaigns.keila_audience.KeilaClient", _client)
    monkeypatch.setattr("sm_newsletter.sending.transport.keila.KeilaClient", _client)


async def _enable_keila(state, *, sender_id: str = "ms_1", base_url: str = "") -> None:
    async with state.session_factory() as db:
        await update_keila_config(db, T, enabled=True, base_url=base_url, sender_id=sender_id)
        await set_keila_api_key(db, T, "keila-secret-key")
        await finalize_session(db)


async def _make_keila_app(*, public_base_url: str = "https://news.example.org", **extra):
    app, state = await build_app(settings={**BASE_SETTINGS, **extra})
    app.state.sm.settings.public_base_url = public_base_url
    return app, state


def _page_resp(count: int) -> httpx.Response:
    return httpx.Response(
        200, json={"data": [], "meta": {"count": count, "page": 0, "page_count": 1}}
    )


def test_parse_audience_keila_segment() -> None:
    parsed = audience.parse_audience("keila_segment:seg_42")
    assert (parsed.kind, parsed.keila_segment_id) == ("keila_segment", "seg_42")
    bad_vals = (
        "keila_segment:",
        "keila_segment:a/b",
        "keila_segment:x\ny",
        "keila_segment:" + "a" * 65,
    )
    for bad in bad_vals:
        with pytest.raises(InvalidAudience):
            audience.parse_audience(bad)


async def test_access_lists_and_draft_crud() -> None:
    _app, state = await _make_keila_app()
    try:
        await seed_list(state, T)
        async with state.session_factory() as db:
            assert await access.readable_lists(db, tenant_id=T, roles=[]) == ["news"]
            with pytest.raises(KeilaNotConfigured):
                await access.check_list(db, tenant_id=T, type_key=K, roles=[])
            with pytest.raises(NotFound):
                await access.require_list(db, tenant_id=T, list_type_key=K, roles=[])

        await _enable_keila(state)
        async with state.session_factory() as db:
            assert await access.readable_lists(db, tenant_id=T, roles=[]) == [K, "news"]
            created = await drafts.create_draft(
                db, tenant_id=T, data=CampaignCreate(name="Issue", list_type_key=K), roles=[]
            )
            await finalize_session(db)
            got = await drafts.get_campaign(db, tenant_id=T, campaign_id=created.id, roles=[])
            assert got.list_type_key == K
            items, total = await drafts.list_campaigns(
                db, tenant_id=T, roles=[], status=None, q=None, offset=0, limit=20
            )
            assert total == 1 and items[0].id == created.id
    finally:
        await state.engine.dispose()


async def test_audience_filters_and_count(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/segments/seg_vip":
            seg = {"id": "seg_vip", "name": "VIP", "filter": {"data.vip": True}}
            return httpx.Response(200, json={"data": seg})
        if req.url.path == "/api/v1/segments/seg_missing":
            return httpx.Response(404, json={"error": "not found"})
        if req.url.path == "/api/v1/contacts":
            seen.append(json.loads(req.url.params["filter"]))
            return _page_resp(12)
        raise AssertionError(f"unexpected {req.method} {req.url}")

    _patch_keila_http(monkeypatch, handler)
    _app, state = await _make_keila_app()
    try:
        await _enable_keila(state)
        await seed_list(state, T)
        kw = {
            "tenant_id": T,
            "list_type_key": K,
            "roles": [],
            "default_base_url": "https://keila.test",
        }
        async with state.session_factory() as db:
            assert await audience.audience_filters(db, audience="all", **kw) == []
            assert await audience.audience_filters(db, audience="keila_segment:seg_vip", **kw) == [
                '{"data.vip":true}'
            ]
            with pytest.raises(UnknownSegment):
                await audience.audience_filters(db, audience="keila_segment:seg_missing", **kw)
            with pytest.raises(InvalidAudience):
                await audience.audience_filters(db, audience="tag:vip", **kw)
            with pytest.raises(InvalidAudience):
                await audience.audience_filters(
                    db, tenant_id=T, list_type_key="news", audience="keila_segment:seg_vip",
                    roles=[],
                )
            assert await audience.audience_count(db, audience="all", **kw) == 12
            assert await audience.audience_count(db, audience="keila_segment:seg_vip", **kw) == 12
            assert seen == [{"status": "active"}, {"data.vip": True, "status": "active"}]
    finally:
        await state.engine.dispose()


async def test_schedule_freezes_keila_segment_and_enforces_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/segments/seg_1":
            seg = {"id": "seg_1", "name": "EU", "filter": {"data.region": "eu"}}
            return httpx.Response(200, json={"data": seg})
        raise AssertionError(f"unexpected {req.url}")

    _patch_keila_http(monkeypatch, handler)
    app, state = await _make_keila_app(public_base_url="http://insecure.example.org")
    try:
        await _enable_keila(state)
        async with state.session_factory() as db:
            c = await drafts.create_draft(
                db,
                tenant_id=T,
                data=CampaignCreate(name="Launch", list_type_key=K, subject="Hello"),
                roles=[],
            )
            c = await drafts.update_draft(
                db,
                tenant_id=T,
                campaign_id=c.id,
                patch=CampaignPatch(
                    expected_revision=c.revision, audience="keila_segment:seg_1", body=BODY
                ),
                roles=[],
                default_base_url="https://keila.test",
            )
            await finalize_session(db)
            sched_kw = {
                "tenant_id": T,
                "campaign_id": c.id,
                "roles": [],
                "expected_revision": c.revision,
                "scheduled_at": None,
                "now": NOW,
            }
            with pytest.raises(HttpsRequired):
                await lifecycle.schedule(app, db, **sched_kw)
            app.state.sm.settings.public_base_url = "https://news.example.org"
            scheduled = await lifecycle.schedule(app, db, **sched_kw)
            await finalize_session(db)
            assert scheduled.status == "scheduled"
            render = (
                await db.execute(select(CampaignRender).where(CampaignRender.campaign_id == c.id))
            ).scalar_one()
            assert render.audience_filters == ['{"data.region":"eu"}']
    finally:
        await state.engine.dispose()


async def test_test_send_uses_keila_transport_and_refuses_plaintext_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/api/v1/messages":
            sent.append(json.loads(req.content))
            return httpx.Response(200, json={"data": {"id": "msg_99"}})
        raise AssertionError(f"unexpected {req.method} {req.url}")

    _patch_keila_http(monkeypatch, handler)
    app, state = await _make_keila_app()
    try:
        await _enable_keila(state)
        async with state.session_factory() as db:
            c = await drafts.create_draft(
                db,
                tenant_id=T,
                data=CampaignCreate(name="Test", list_type_key=K, subject="Hi"),
                roles=[],
            )
            c = await drafts.update_draft(
                db,
                tenant_id=T,
                campaign_id=c.id,
                patch=CampaignPatch(expected_revision=c.revision, body=BODY),
                roles=[],
                default_base_url="https://keila.test",
            )
            await finalize_session(db)
            kw = {
                "tenant_id": T,
                "campaign_id": c.id,
                "recipients": ["ada@example.org"],
                "allowed": ["ada@example.org"],
                "roles": [],
                "now": NOW,
            }
            res = await test_send.send_test(app, db, **kw)
            assert res[0].outcome == "accepted"
            assert sent[0]["data"]["sender_id"] == "ms_1"
            assert sent[0]["data"]["recipient_email"] == "ada@example.org"
            assert sent[0]["data"]["subject"] == "[TEST] Hi"

            await db.execute(
                update(KeilaConfig)
                .where(KeilaConfig.tenant_id == T)
                .values(api_key_enc="plaintext-key")
            )
            await finalize_session(db)
            with pytest.raises(SenderNotConfigured):
                await test_send.send_test(app, db, **kw)
    finally:
        await state.engine.dispose()


async def test_api_fields_empty_and_audience_count_without_records_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/segments/seg_1":
            return httpx.Response(200, json={"data": {"id": "seg_1", "name": "S", "filter": {}}})
        if req.url.path == "/api/v1/contacts":
            return _page_resp(7)
        raise AssertionError(f"unexpected {req.url}")

    _patch_keila_http(monkeypatch, handler)
    app, state = await _make_keila_app()
    try:
        await _enable_keila(state)
        headers = {"x-perms": constants.PERM_VIEW}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_fields = await client.get("/api/newsletter/lists/keila/fields", headers=headers)
            assert r_fields.status_code == 200 and r_fields.json() == []
            r_count = await client.get(
                "/api/newsletter/lists/keila/audience-count",
                params={"audience": "keila_segment:seg_1"},
                headers=headers,
            )
            assert r_count.status_code == 200 and r_count.json() == {"count": 7}
    finally:
        await state.engine.dispose()
