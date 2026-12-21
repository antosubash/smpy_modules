"""The domain events the mounted modules offer as webhooks, on the real host."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from simple_module_hosting.auth.csrf import CSRF_HEADER

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "host"))

from simple_module_core.eventing.events import EventBus  # noqa: E402
from simple_module_db import tenant_context  # noqa: E402
from sm_events.contracts.events import EventPublished  # noqa: E402
from sm_events.integrations import webhooks as events_webhooks  # noqa: E402
from sm_images.integrations import webhooks as images_webhooks  # noqa: E402
from sm_records.integrations import webhooks as records_webhooks  # noqa: E402
from sm_webhooks.contracts import all_events  # noqa: E402
from sm_webhooks.delivery import forward  # noqa: E402

ADMIN = ("admin@example.test", "Admin-pass-12345!")
PRODUCERS = {
    "events": ("modules/events/sm_events", events_webhooks),
    "images": ("modules/images/sm_images", images_webhooks),
    "records": ("modules/records/sm_records", records_webhooks),
}


@pytest.fixture
def host(migrated_db, monkeypatch):
    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{migrated_db}")
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_EMAIL", ADMIN[0])
    monkeypatch.setenv("SM_USERS_BOOTSTRAP_PASSWORD", ADMIN[1])
    monkeypatch.setenv("SM_RATE_LIMIT_PUBLIC", "100000/minute")
    monkeypatch.setenv("SM_BG_TASKS_TASK_ALWAYS_EAGER", "true")
    # Queue the deliveries, never send them.
    monkeypatch.setattr("sm_webhooks.contracts.emit.kick_after_commit", lambda db: None)
    sys.modules.pop("main", None)
    try:
        yield importlib.import_module("main").app
    finally:
        sys.modules.pop("main", None)


@pytest.mark.parametrize("module", PRODUCERS)
def test_every_forward_is_registered_and_labelled(module):
    path, producer = PRODUCERS[module]
    offered = {spec.name: spec.label_key for spec in all_events()}
    labels = json.loads((REPO / path / "locales/en.json").read_text(encoding="utf-8"))["webhooks"]
    keys = {key for _, key in producer.FORWARDS}
    assert keys == set(labels)
    for key in keys:
        assert offered[f"{module}.{key}"] == f"{module}.webhooks.{key}"


def test_a_worker_bus_knows_the_durable_forwards():
    bus = EventBus()
    forward.subscribe(bus, None)
    for event_type, key in events_webhooks.FORWARDS:
        assert bus.durable.handler_names(event_type) == [f"sm_webhooks.forward.events.{key}"]


async def _poll_deliveries(http: httpx.AsyncClient, count: int) -> list[dict]:
    for _ in range(50):
        found = await http.get("/api/webhooks/deliveries")
        assert found.status_code == 200, found.text
        if found.json()["total"] >= count:
            break
        await asyncio.sleep(0.1)
    return found.json()["items"]


async def test_record_write_and_published_event_queue_deliveries(host):
    async with (
        host.router.lifespan_context(host),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://test") as http,
    ):
        signed = await http.post(
            "/api/users/auth/login", data={"username": ADMIN[0], "password": ADMIN[1]}
        )
        assert signed.status_code in (200, 204), signed.text
        version = str(host.state.sm.inertia_config.version)
        page = await http.get(
            "/admin/webhooks/", headers={"X-Inertia": "true", "X-Inertia-Version": version}
        )
        http.headers[CSRF_HEADER] = page.json()["props"]["csrfToken"]

        endpoint = await http.post(
            "/api/webhooks/endpoints",
            json={
                "name": "CRM",
                "url": "https://1.1.1.1/hook",
                "events": ["records.created", "events.published"],
            },
        )
        assert endpoint.status_code in (200, 201), endpoint.text

        fields = [{"key": "title", "type": "text", "label": "Title"}]
        made = await http.post(
            "/api/records/types", json={"key": "lead", "label": "Lead", "fields": fields}
        )
        assert made.status_code in (200, 201), made.text
        record = await http.post("/api/records/types/lead/records", json={"data": {"title": "Ada"}})
        assert record.status_code in (200, 201), record.text

        event_id = uuid.uuid4()
        with tenant_context("default"):
            async with host.state.sm.db.session_factory() as db:
                await host.state.sm.event_bus.publish_durable(
                    EventPublished("default", event_id, uuid.uuid4(), "uid-1", datetime.now(UTC)),
                    db,
                )
                from simple_module_db import finalize_session, mark_written

                mark_written(db)
                await finalize_session(db)

        rows = await _poll_deliveries(http, 2)
    assert sorted(row["event_name"] for row in rows) == ["events.published", "records.created"]
