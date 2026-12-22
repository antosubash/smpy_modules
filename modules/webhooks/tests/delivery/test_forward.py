"""Domain events forwarded as webhooks (``forward_event`` and its subscriptions)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from simple_module_core.eventing.durable_events import DurableContext
from simple_module_core.eventing.events import Event, EventBus
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.contracts import forward_event, forwarding, get_event, registry
from sm_webhooks.core import sealed_secret, tenancy
from sm_webhooks.delivery import forward
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint
from sqlalchemy import select


@dataclass
class OrderShipped(Event):
    tenant_id: str
    order_id: uuid.UUID
    at: datetime


@dataclass
class Tenantless(Event):
    order_id: int


ORDER = uuid.UUID(int=7)
AT = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
NAME = "orders.shipped"


@pytest.fixture(autouse=True)
def _own_registry(monkeypatch: pytest.MonkeyPatch):
    """Forwards declared here never reach another test."""
    monkeypatch.setattr(forwarding, "_FORWARDS", {})
    monkeypatch.setattr(registry, "_REGISTRY", dict(registry._REGISTRY))
    with patch("sm_webhooks.contracts.emit.kick_after_commit") as kick:
        yield kick


async def _endpoint(db_state, tenant: str, events: list[str]) -> uuid.UUID:
    now = utcnow()
    with tenancy.tenant_context(tenant):
        async with db_state.session_factory() as db:
            endpoint = WebhookEndpoint(
                name=tenant,
                url="https://hooks.example.com/x",
                events=events,
                signing_secret=sealed_secret.seal_secret("whsec_1"),
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            db.add(endpoint)
            await db.flush()
            endpoint_id = endpoint.id
            await finalize_session(db)
    return endpoint_id


async def _deliveries(db_state) -> list[WebhookDelivery]:
    async with db_state.session_factory() as db:
        stmt = tenancy.all_tenants(select(WebhookDelivery))
        with tenancy.tenant_context("acme"):
            acme = list((await db.execute(stmt)).scalars())
        with tenancy.tenant_context("globex"):
            return acme + list((await db.execute(stmt)).scalars())


def _app(db_state) -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(sm=SimpleNamespace(db=db_state)))


def test_declaring_registers_the_event_and_refuses_conflicts():
    spec = forward_event(OrderShipped, NAME, "orders.webhooks.shipped")
    assert get_event(NAME) == spec
    assert forward_event(OrderShipped, NAME, "orders.webhooks.shipped") == spec
    with pytest.raises(ValueError, match="already forwards"):
        forward_event(OrderShipped, NAME, "orders.webhooks.shipped", durable=True)
    with pytest.raises(ValueError, match="tenant_id"):
        forward_event(Tenantless, "orders.tenantless", "orders.webhooks.tenantless")


@pytest.mark.unbound_tenant
async def test_in_process_event_reaches_only_its_tenants_subscribed_endpoints(db_state):
    wanted = await _endpoint(db_state, "acme", [NAME])
    await _endpoint(db_state, "acme", ["orders.cancelled"])
    await _endpoint(db_state, "globex", [NAME])
    forward_event(OrderShipped, NAME, "orders.webhooks.shipped")
    bus = EventBus()
    forward.subscribe(bus, _app(db_state))

    await bus.publish(OrderShipped("acme", ORDER, AT))

    (row,) = await _deliveries(db_state)
    assert (row.tenant_id, row.endpoint_id, row.event_name) == ("acme", wanted, NAME)
    assert row.payload["event"] == NAME
    assert row.payload["event_id"] == row.event_id
    assert row.payload["data"] == {"order_id": str(ORDER), "at": "2026-12-21T09:30:00Z"}


@pytest.mark.unbound_tenant
async def test_a_tenant_without_an_endpoint_is_looked_up_once_per_second(db_state, monkeypatch):
    await _endpoint(db_state, "globex", [NAME])
    forward_event(OrderShipped, NAME, "orders.webhooks.shipped")
    bus = EventBus()
    forward.subscribe(bus, _app(db_state))
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(forward, "time", SimpleNamespace(monotonic=lambda: clock.now))

    with patch.object(forward, "emit_event", wraps=forward.emit_event) as emit:
        await bus.publish(OrderShipped("acme", ORDER, AT))
        await bus.publish(OrderShipped("acme", ORDER, AT))
        assert emit.call_count == 1
        await bus.publish(OrderShipped("globex", ORDER, AT))
        await _endpoint(db_state, "acme", [NAME])
        clock.now += forward.NO_ENDPOINT_SECONDS
        await bus.publish(OrderShipped("acme", ORDER, AT))
        await bus.publish(OrderShipped("acme", ORDER, AT))

    assert sorted(row.tenant_id for row in await _deliveries(db_state)) == [
        "acme",
        "acme",
        "globex",
    ]


@pytest.mark.unbound_tenant
async def test_in_process_failure_is_logged_and_does_not_reach_the_publisher(db_state, caplog):
    forward_event(OrderShipped, NAME, "orders.webhooks.shipped")
    bus = EventBus()
    forward.subscribe(bus, _app(db_state))
    with (
        patch.object(forward, "emit_event", side_effect=RuntimeError("secret detail")),
        caplog.at_level(logging.WARNING),
    ):
        await bus.publish(OrderShipped("acme", ORDER, AT))
    assert "could not queue orders.shipped (RuntimeError)" in caplog.text
    assert "secret detail" not in caplog.text


@pytest.mark.unbound_tenant
async def test_worker_without_an_app_uses_the_worker_sessions(db_state):
    await _endpoint(db_state, "acme", [NAME])
    forward_event(OrderShipped, NAME, "orders.webhooks.shipped")
    bus = EventBus()
    forward.subscribe(bus, None)
    with patch(
        "sm_webhooks.core.worker.worker_session_factory", return_value=db_state.session_factory
    ):
        await bus.publish(OrderShipped("acme", ORDER, AT))
    assert len(await _deliveries(db_state)) == 1


@pytest.mark.unbound_tenant
async def test_durable_event_is_queued_in_the_outbox_transaction(db_state):
    await _endpoint(db_state, "acme", [NAME])
    forward_event(OrderShipped, NAME, "orders.webhooks.shipped", durable=True)
    bus = EventBus()
    forward.subscribe(bus, _app(db_state))
    event = OrderShipped("acme", ORDER, AT)

    await bus.publish(event)  # the in-process path must not queue a second copy
    assert await _deliveries(db_state) == []
    (name,) = bus.durable.handler_names(OrderShipped)
    assert name == "sm_webhooks.forward.orders.shipped"
    subscription = bus.durable.lookup(bus._event_key(OrderShipped), name)
    assert subscription is not None

    with tenancy.tenant_context("acme"):
        async with db_state.session_factory() as db:
            await subscription.handler(event, DurableContext(db=db, attempt=1))
            await db.rollback()  # the attempt failed: nothing is queued
        assert await _deliveries(db_state) == []
        async with db_state.session_factory() as db:
            await subscription.handler(event, DurableContext(db=db, attempt=2))
            await finalize_session(db)
    assert len(await _deliveries(db_state)) == 1
