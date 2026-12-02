"""Tests for mixed multi-tenant Keila + SMTP dispatch ticks."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from sm_newsletter.campaigns.lifecycle import split_paused
from sm_newsletter.core import constants
from sm_newsletter.core.settings import NewsletterSettings
from sm_newsletter.sending.dispatch import tick
from tests.keila.test_keila_sending import (
    HTTPS_BASE,
    _contacts_resp,
    _seed_keila_campaign,
    _setup_keila,
)
from tests.support.app import SECRET
from tests.support.campaign_world import campaign_row, seed_campaign, seed_render
from tests.support.deliver_world import FakeTransport
from tests.support.freeze_world import DUE, pinned, subscribers, world
from tests.support.records_seed import seed_list
from tests.support.sending import NOW

pytestmark = pytest.mark.unbound_tenant


async def test_mixed_multitenant_tick_and_keila_only_skips_smtp(tmp_path):
    _, state, _ = await world(tmp_path)
    try:
        await _setup_keila(state, "tenant-a", api_key="key-bad")
        await _setup_keila(state, "tenant-b", api_key="key-good")
        await seed_list(state, "tenant-c", key="news")
        await subscribers(state, 1, tenant="tenant-c", key="news", prefix="smtp")

        keila_sent: list[str] = []

        def keila_handler(req: httpx.Request) -> httpx.Response:
            auth = req.headers.get("authorization", "")
            if req.method == "GET":
                contact = {"id": "cnt_1", "email": "u@example.org", "first_name": "U"}
                return _contacts_resp([contact])
            if auth == "Bearer key-bad":
                return httpx.Response(403)
            keila_sent.append(auth)
            return httpx.Response(200, json={"data": {"id": "m_1"}})

        cid_a = await _seed_keila_campaign(state, "tenant-a")
        cid_b = await _seed_keila_campaign(state, "tenant-b")
        cid_c = await seed_campaign(
            state, "tenant-c", status="scheduled", list_key="news", scheduled_at=DUE
        )
        await seed_render(state, "tenant-c", cid_c, public_base=HTTPS_BASE)

        smtp = FakeTransport()
        settings = NewsletterSettings(transport="console", daily_limit=100, per_minute_limit=100)
        summary = await tick(
            state.session_factory,
            settings=settings,
            secret=SECRET,
            transport=smtp,
            clock=pinned(NOW),
            keila_transport=httpx.MockTransport(keila_handler),
        )
        assert summary.started == 3
        assert (
            split_paused((await campaign_row(state, "tenant-a", cid_a)).paused_reason)[0]
            == constants.PAUSE_KEILA_AUTH
        )
        assert (await campaign_row(state, "tenant-b", cid_b)).status == "sent"
        assert (await campaign_row(state, "tenant-c", cid_c)).status == "sent"
        assert keila_sent == ["Bearer key-good"] and len(smtp.sent) == 1

        class ExplodingSmtp:
            name = "smtp"
            supports_list_unsubscribe = True

            def session(self):
                raise AssertionError("SMTP session must not be opened for Keila-only tick")

        cid_only = await _seed_keila_campaign(state, "tenant-b")
        s2 = await tick(
            state.session_factory,
            settings=settings,
            secret=SECRET,
            transport=ExplodingSmtp(),  # type: ignore[arg-type]
            clock=pinned(NOW + timedelta(minutes=2)),
            keila_transport=httpx.MockTransport(keila_handler),
        )
        assert s2.started == 1 and s2.spent == 1
        assert (await campaign_row(state, "tenant-b", cid_only)).status == "sent"
    finally:
        await state.engine.dispose()
