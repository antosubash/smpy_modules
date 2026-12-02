"""Tests for Keila freeze, classify, deliver, and multi-tenant mixed dispatch ticks."""

from __future__ import annotations

import json

import httpx
import pytest
from simple_module_db import finalize_session
from sm_newsletter.campaigns.lifecycle import split_paused
from sm_newsletter.core import constants, crypto
from sm_newsletter.core.suppression import suppress
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.keila.config import set_keila_api_key, update_keila_config
from sm_newsletter.models import CampaignRender
from sm_newsletter.sending.classify import Verdict, classify
from sm_newsletter.sending.deliver import deliver_one
from sm_newsletter.sending.freeze import freeze
from sm_newsletter.sending.freeze_keila import merge_active_filter
from sm_newsletter.sending.transport import DeliveryResult, KeilaTransport
from sqlalchemy import update
from tests.support.app import SECRET
from tests.support.campaign_world import campaign_row, seed_campaign, seed_render, send_rows
from tests.support.deliver_world import FREE
from tests.support.freeze_world import DUE, pinned, world
from tests.support.sending import NOW, T

pytestmark = pytest.mark.unbound_tenant

KEILA_URL = "https://keila.example.org"
HTTPS_BASE = "https://news.example.org"


async def _setup_keila(state, tenant: str, api_key: str = "k-secret", sender_id: str = "snd_1"):
    crypto.set_secret_provider(lambda: SECRET)
    with tenant_scope(tenant):
        async with state.session_factory() as db:
            await update_keila_config(
                db, tenant, enabled=True, base_url=KEILA_URL, sender_id=sender_id
            )
            await set_keila_api_key(db, tenant, api_key)
            await finalize_session(db)


async def _seed_keila_campaign(
    state,
    tenant: str,
    *,
    filters: list[str] | None = None,
    base: str = HTTPS_BASE,
) -> int:
    cid = await seed_campaign(
        state, tenant, status="scheduled", list_key=constants.KEILA_LIST_KEY, scheduled_at=DUE
    )
    await seed_render(state, tenant, cid, public_base=base)
    with tenant_scope(tenant):
        async with state.session_factory() as db:
            await db.execute(
                update(CampaignRender)
                .where(CampaignRender.tenant_id == tenant, CampaignRender.campaign_id == cid)
                .values(audience_filters=list(filters or []), content_base=base)
            )
            await finalize_session(db)
    return cid


def _contacts_resp(items: list[dict]) -> httpx.Response:
    return httpx.Response(
        200, json={"data": items, "meta": {"page": 0, "page_count": 1, "count": len(items)}}
    )


def test_classify_keila_verdicts():
    assert classify(DeliveryResult("accepted", 200, "m1", "data"), is_keila=True) == Verdict(
        "sent", False
    )
    assert classify(DeliveryResult("failed", 403, "bad key", "auth"), is_keila=True) == Verdict(
        "pause", True, pause_code=constants.PAUSE_KEILA_AUTH
    )
    for code in (400, 402, 404, 422):
        assert classify(
            DeliveryResult("rejected", code, "bad req", "data"), is_keila=True
        ) == Verdict("fail", False, error_kind=constants.ERROR_INVALID_MESSAGE)
    for code in (429, 503):
        assert classify(DeliveryResult("failed", code, "err", "data"), is_keila=True) == Verdict(
            "retry", True
        )
    assert classify(DeliveryResult("unknown", None, "timeout", "data"), is_keila=True) == Verdict(
        "unknown", False, error_kind=constants.ERROR_OUTCOME_UNKNOWN
    )


def test_merge_active_filter():
    assert merge_active_filter([]) == {"status": "active"}
    assert merge_active_filter(['{"data.country":"AT"}']) == {
        "data.country": "AT",
        "status": "active",
    }
    assert merge_active_filter(['{"status":"active","data.vip":true}']) == {
        "$and": [{"status": "active"}, {"status": "active", "data.vip": True}]
    }


async def test_freeze_keila_segment_suppressed_and_errors(tmp_path):
    _, state, _ = await world(tmp_path)
    try:
        await _setup_keila(state, T)
        with tenant_scope(T):
            async with state.session_factory() as db:
                await suppress(
                    db,
                    tenant_id=T,
                    email="blocked@example.org",
                    reason=constants.REASON_UNSUBSCRIBED,
                    source="admin",
                    list_type_key=constants.KEILA_LIST_KEY,
                    now=NOW,
                )
                await finalize_session(db)

        seen_filters: list[dict] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_filters.append(json.loads(req.url.params["filter"]))
            return _contacts_resp(
                [
                    {"id": "cnt_1", "email": "alice@example.org", "first_name": "Alice"},
                    {"id": "cnt_2", "email": "blocked@example.org", "first_name": "Bob"},
                ]
            )

        cid = await _seed_keila_campaign(state, T, filters=['{"data.country":"AT"}'])
        res = await freeze(
            state.session_factory,
            tenant_id=T,
            campaign_id=cid,
            now=NOW,
            clock=pinned(NOW),
            keila_transport=httpx.MockTransport(handler),
        )
        assert res.started and res.queued == 1 and res.suppressed == 1
        assert seen_filters == [{"data.country": "AT", "status": "active"}]
        assert [(r.record_uuid, r.email, r.status) for r in await send_rows(state, T, cid)] == [
            ("cnt_1", "alice@example.org", "queued"),
            ("cnt_2", "blocked@example.org", "suppressed"),
        ]

        # Non-HTTPS pauses with https_required; 403 -> keila_auth; 503 -> stays scheduled
        cid_http = await _seed_keila_campaign(state, T, base="http://news.example.org")
        res_http = await freeze(
            state.session_factory,
            tenant_id=T,
            campaign_id=cid_http,
            now=NOW,
            clock=pinned(NOW),
            keila_transport=httpx.MockTransport(handler),
        )
        assert not res_http.started
        assert (
            split_paused((await campaign_row(state, T, cid_http)).paused_reason)[0]
            == constants.PAUSE_HTTPS_REQUIRED
        )

        cid_auth = await _seed_keila_campaign(state, T)
        await freeze(
            state.session_factory,
            tenant_id=T,
            campaign_id=cid_auth,
            now=NOW,
            clock=pinned(NOW),
            keila_transport=httpx.MockTransport(lambda _: httpx.Response(403)),
        )
        assert (
            split_paused((await campaign_row(state, T, cid_auth)).paused_reason)[0]
            == constants.PAUSE_KEILA_AUTH
        )

        cid_503 = await _seed_keila_campaign(state, T)
        await freeze(
            state.session_factory,
            tenant_id=T,
            campaign_id=cid_503,
            now=NOW,
            clock=pinned(NOW),
            keila_transport=httpx.MockTransport(lambda _: httpx.Response(503)),
        )
        assert (await campaign_row(state, T, cid_503)).status == "scheduled"
    finally:
        await state.engine.dispose()


async def test_deliver_keila_sends_contact_id_without_records(tmp_path):
    _, state, _ = await world(tmp_path)
    try:
        await _setup_keila(state, T)
        sent_payloads: list[dict] = []

        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "GET":
                return _contacts_resp(
                    [{"id": "cnt_99", "email": "zoe@example.org", "first_name": "Zoe"}]
                )
            sent_payloads.append(json.loads(req.content))
            return httpx.Response(200, json={"data": {"id": "msg_1"}})

        mock = httpx.MockTransport(handler)
        cid = await _seed_keila_campaign(state, T)
        assert (
            await freeze(
                state.session_factory,
                tenant_id=T,
                campaign_id=cid,
                now=NOW,
                clock=pinned(NOW),
                keila_transport=mock,
            )
        ).started

        kt = KeilaTransport(KEILA_URL, "k-secret", "snd_1", http_transport=mock)
        async with kt.session() as sess:
            step = await deliver_one(
                state.session_factory,
                sess,
                FREE,
                tenant_id=T,
                campaign_id=cid,
                secret=SECRET,
                list_unsubscribe=False,
                clock=pinned(NOW),
            )
        assert step is not None and step.spent and step.verdict.action == "sent"
        assert sent_payloads[0]["data"]["contact_id"] == "cnt_99"
        assert "recipient_email" not in sent_payloads[0]["data"]
    finally:
        await state.engine.dispose()
