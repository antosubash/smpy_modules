"""Tests for ``sm_webhooks.contracts`` and ``bind_bus_event``."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from simple_module_core.eventing.events import Event, EventBus
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.contracts import (
    all_events,
    emit_event,
    emit_event_in_worker,
    get_event,
    register_event,
)
from sm_webhooks.core import bus_bridge, constants, sealed_secret, tenancy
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


async def test_emit_event_rejects_oversized_payload(db):
    huge = {"blob": "x" * (constants.MAX_PAYLOAD_BYTES + 100)}
    with pytest.raises(WebhookValidationError) as exc:
        await emit_event(db, "orders.created", huge)
    assert exc.value.code == "payload_too_large"


@pytest.mark.unbound_tenant
async def test_emit_event_in_worker_and_bus_bridge(db_state):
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

    @dataclass
    class _ShippedEvent(Event):
        order_id: str
        tenant_id: str = "default"

    bus = EventBus()
    fake_app = SimpleNamespace(state=SimpleNamespace(sm=SimpleNamespace(db=db_state)))
    bus_bridge.bind_bus_event(
        bus,
        fake_app,
        _ShippedEvent,
        "orders.shipped",
        lambda ev: {"order_id": ev.order_id},
    )
    with patch("sm_webhooks.contracts.emit.kick_after_commit"):
        await bus.publish(_ShippedEvent(order_id="b1"))

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            rows = (await s.execute(select(WebhookDelivery))).scalars().all()
            assert len(rows) == 2
