"""Tests for delivery tick: retries, exponential backoff, dead-lettering, and circuit breaker."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.core import constants, sealed_secret, tenancy
from sm_webhooks.core.settings import WebhooksSettings
from sm_webhooks.delivery.tick import backoff_delay, deliver_due
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint


async def _public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def test_backoff_schedule_matches_spec():
    assert [backoff_delay(i) for i in range(1, 6)] == [
        timedelta(minutes=1),
        timedelta(minutes=5),
        timedelta(minutes=30),
        timedelta(hours=2),
        timedelta(hours=8),
    ]


@pytest.mark.unbound_tenant
async def test_delivery_retries_with_backoff_and_trips_circuit_breaker(db_state):
    now = utcnow()
    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="Flaky",
                url="https://hooks.example.com/flaky",
                events=["orders.created"],
                signing_secret=sealed_secret.seal_secret("whsec_secret"),
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            s.add(ep)
            await s.flush()
            d = WebhookDelivery(
                endpoint_id=ep.id,
                event_name="orders.created",
                event_id="evt-retry-1",
                payload={"id": 1},
                status=constants.STATUS_PENDING,
                attempts=0,
                next_attempt_at=now,
                created_at=now,
            )
            s.add(d)
            await finalize_session(s)
            ep_id, del_id = ep.id, d.id

    cfg = WebhooksSettings(max_consecutive_failures=1)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(500, text="server error"))
    ) as client:
        t = now
        observed_delays: list[timedelta] = []
        for expected_attempt in range(1, constants.MAX_ATTEMPTS):
            stats = await deliver_due(
                db_state.session_factory,
                settings=cfg,
                now=t,
                client=client,
                resolver=_public_resolver,
            )
            assert stats.failed == 1
            with tenancy.tenant_scope("default"):
                async with db_state.session_factory() as s:
                    row = await s.get(WebhookDelivery, del_id)
                    assert row is not None
                    assert row.status == constants.STATUS_FAILED
                    assert row.attempts == expected_attempt
                    assert row.http_status == 500
                    observed_delays.append(row.next_attempt_at - t)
                    t = row.next_attempt_at

        assert observed_delays == [
            timedelta(minutes=1),
            timedelta(minutes=5),
            timedelta(minutes=30),
            timedelta(hours=2),
            timedelta(hours=8),
        ]

        # Final (6th) attempt marks dead and trips circuit breaker (threshold=1).
        stats = await deliver_due(
            db_state.session_factory,
            settings=cfg,
            now=t,
            client=client,
            resolver=_public_resolver,
        )
        assert stats.dead == 1

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            row = await s.get(WebhookDelivery, del_id)
            ep = await s.get(WebhookEndpoint, ep_id)
            assert row is not None and ep is not None
            assert row.status == constants.STATUS_DEAD
            assert row.attempts == constants.MAX_ATTEMPTS
            assert ep.enabled is False
            assert ep.consecutive_failures == 1
            assert ep.disabled_reason == constants.DISABLED_REASON_FAILURES


@pytest.mark.unbound_tenant
async def test_delivery_success_resets_consecutive_failures(db_state):
    now = utcnow()
    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="Healthy",
                url="https://hooks.example.com/ok",
                events=["orders.created"],
                signing_secret=sealed_secret.seal_secret("whsec_secret"),
                enabled=True,
                consecutive_failures=4,
                created_at=now,
                updated_at=now,
            )
            s.add(ep)
            await s.flush()
            d = WebhookDelivery(
                endpoint_id=ep.id,
                event_name="orders.created",
                event_id="evt-ok-1",
                payload={"id": 2},
                status=constants.STATUS_PENDING,
                attempts=0,
                next_attempt_at=now,
                created_at=now,
            )
            s.add(d)
            await finalize_session(s)
            ep_id, del_id = ep.id, d.id

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(204))
    ) as client:
        stats = await deliver_due(
            db_state.session_factory,
            settings=WebhooksSettings(),
            now=now,
            client=client,
            resolver=_public_resolver,
        )
    assert stats.delivered == 1

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            row = await s.get(WebhookDelivery, del_id)
            ep = await s.get(WebhookEndpoint, ep_id)
            assert row is not None and ep is not None
            assert row.status == constants.STATUS_DELIVERED
            assert row.delivered_at is not None
            assert ep.consecutive_failures == 0


@pytest.mark.unbound_tenant
async def test_claim_returns_only_claimed_rows_and_per_delivery_clock(db_state):
    import socket
    from unittest.mock import patch

    from sm_webhooks.delivery.tick import _claim_due_ids
    from sm_webhooks.delivery.transport import send_webhook

    now = utcnow()
    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="ClockEP",
                url="https://hooks.example.com/clock",
                events=["orders.created"],
                signing_secret=sealed_secret.seal_secret("whsec_clock"),
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            s.add(ep)
            await s.flush()
            d1 = WebhookDelivery(
                endpoint_id=ep.id,
                event_name="orders.created",
                event_id="evt-c1",
                payload={"i": 1},
                next_attempt_at=now,
                created_at=now,
            )
            s.add(d1)
            await finalize_session(s)
            d1_id = d1.id

        first, _lease1 = await _claim_due_ids(db_state.session_factory, now, 10)
        second, _lease2 = await _claim_due_ids(db_state.session_factory, now, 10)
        assert first == [d1_id]
        assert second == []

    # NUL byte stripping + streamed oversized response truncation.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, content=b"ok\x00" + b"a" * 2048)
        )
    ) as client:
        outcome = await send_webhook(
            url="https://hooks.example.com/ok",
            event_name="orders.created",
            event_id="evt-nul",
            payload={"ok": True},
            signing_secret="whsec_test",
            client=client,
            resolver=_public_resolver,
        )
        assert outcome.delivered is True
        assert outcome.response_snippet is not None
        assert "\x00" not in outcome.response_snippet
        assert len(outcome.response_snippet) <= constants.RESPONSE_SNIPPET_MAX_BYTES

    # Transient DNS EAI_AGAIN is retryable.
    with patch("socket.getaddrinfo", side_effect=socket.gaierror(socket.EAI_AGAIN, "try again")):
        outcome = await send_webhook(
            url="https://hooks.example.com/dns",
            event_name="orders.created",
            event_id="evt-dns",
            payload={"ok": True},
            signing_secret="whsec_test",
        )
        assert outcome.delivered is False
        assert outcome.retryable is True
        assert outcome.error_code == constants.ERR_DNS_TRANSIENT

    # Non-ASCII legacy header returns terminal invalid_header instead of raising.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as client:
        outcome = await send_webhook(
            url="https://hooks.example.com/unicode",
            event_name="orders.übermittelt",
            event_id="evt-u",
            payload={"ok": True},
            signing_secret="whsec_test",
            client=client,
            resolver=_public_resolver,
        )
        assert outcome.delivered is False
        assert outcome.retryable is False
        assert outcome.error_code == constants.ERR_INVALID_HEADER

    # Worker settings hydration failure must propagate (never fall back to enabled=True).
    with (
        patch("sm_webhooks.delivery.tick.settings_for_worker", side_effect=RuntimeError("db down")),
        pytest.raises(RuntimeError, match="db down"),
    ):
        await deliver_due(db_state.session_factory, now=now)
