"""Tests for ``sm_webhooks.contracts``."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.contracts import (
    all_events,
    emit_event,
    emit_event_in_worker,
    get_event,
    register_event,
)
from sm_webhooks.core import constants, sealed_secret, tenancy
from sm_webhooks.core.errors import WebhookValidationError
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint
from sqlalchemy import select


def test_register_event_idempotent_and_rejects_conflicts():
    spec = register_event("orders.created", "orders.webhooks.created")
    assert get_event("orders.created") == spec
    # Equal re-register is a no-op.
    assert register_event("orders.created", "orders.webhooks.created") == spec
    assert any(e.name == constants.EVENT_TEST for e in all_events())

    with pytest.raises(ValueError):
        register_event("orders.created", "orders.webhooks.different")
    with pytest.raises(ValueError):
        register_event("*", "bad.wildcard")
    with pytest.raises(ValueError):
        register_event("orders.übermittelt", "bad.non_ascii")
    with pytest.raises(ValueError):
        register_event("orders.with space", "bad.space")
    with pytest.raises(ValueError):
        register_event("orders..double", "bad.empty_segment")


async def test_emit_event_matches_subscribed_enabled_endpoints(db):
    now = utcnow()
    ep_match = WebhookEndpoint(
        name="Match",
        url="https://hooks.example.com/match",
        events=["orders.created"],
        signing_secret=sealed_secret.seal_secret("whsec_1"),
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    ep_other = WebhookEndpoint(
        name="Other",
        url="https://hooks.example.com/other",
        events=["orders.cancelled"],
        signing_secret=sealed_secret.seal_secret("whsec_2"),
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    ep_disabled = WebhookEndpoint(
        name="Disabled",
        url="https://hooks.example.com/disabled",
        events=["orders.created"],
        signing_secret=sealed_secret.seal_secret("whsec_3"),
        enabled=False,
        created_at=now,
        updated_at=now,
    )
    db.add_all([ep_match, ep_other, ep_disabled])
    await db.flush()

    with patch("sm_webhooks.contracts.emit.kick_after_commit") as kick:
        ids = await emit_event(db, "orders.created", {"order_id": "123"}, event_id="evt-1")
    assert len(ids) == 1
    kick.assert_called_once()

    delivery = await db.get(WebhookDelivery, ids[0])
    assert delivery is not None
    assert delivery.endpoint_id == ep_match.id
    assert delivery.event_id == "evt-1"
    assert delivery.payload == {"order_id": "123"}


async def test_emit_event_rejects_oversized_and_invalid_payloads_and_headers(db):
    # Exact payload boundary: 65536 bytes accepted, 65537 rejected.
    overhead = len(b'{"blob":""}')
    exact = {"blob": "x" * (constants.MAX_PAYLOAD_BYTES - overhead)}
    with patch("sm_webhooks.contracts.emit.kick_after_commit"):
        await emit_event(db, "orders.created", exact, event_id="a" * constants.EVENT_ID_LEN)

    over = {"blob": "x" * (constants.MAX_PAYLOAD_BYTES - overhead + 1)}
    with pytest.raises(WebhookValidationError) as exc:
        await emit_event(db, "orders.created", over)
    assert exc.value.code == "payload_too_large"

    for bad_val in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(WebhookValidationError) as exc:
            await emit_event(db, "orders.created", {"nested": [bad_val]})
        assert exc.value.code == "invalid_payload"

    for bad_name in ("orders.übermittelt", "orders.with space", "a." + "b" * 127):
        with pytest.raises(WebhookValidationError) as exc:
            await emit_event(db, bad_name, {"ok": True})
        assert exc.value.code == "invalid_event_name"

    for bad_id in ("evt-über", "evt space", "a" * (constants.EVENT_ID_LEN + 1)):
        with pytest.raises(WebhookValidationError) as exc:
            await emit_event(db, "orders.created", {"ok": True}, event_id=bad_id)
        assert exc.value.code == "invalid_event_id"


@pytest.mark.unbound_tenant
async def test_emit_event_in_worker(db_state):
    now = utcnow()
    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            s.add(
                WebhookEndpoint(
                    name="WorkerEP",
                    url="https://hooks.example.com/w",
                    events=["orders.shipped"],
                    signing_secret=sealed_secret.seal_secret("whsec_w"),
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            await finalize_session(s)

    with (
        patch(
            "sm_webhooks.contracts._worker.worker_session_factory",
            return_value=db_state.session_factory,
        ),
        patch("sm_webhooks.contracts.emit.kick_after_commit"),
    ):
        ids = await emit_event_in_worker("orders.shipped", {"id": "w1"}, tenant_id="default")
    assert len(ids) == 1

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            rows = (await s.execute(select(WebhookDelivery))).scalars().all()
            assert len(rows) == 1
