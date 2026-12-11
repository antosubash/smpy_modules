from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from simple_module_db import all_tenants
from sm_notifications.core import retention
from sm_notifications.core.retention import prune, prune_due
from sm_notifications.core.tenancy import all_tenants as tagged
from sm_notifications.core.tenancy import tenant_scope
from sm_notifications.models import Delivery, Notification
from sqlalchemy import select

from tests.delivery.support import FakeRuntime

NOW = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)


async def _note(db, title, age_days):
    note = Notification(
        user_id="u", kind="demo.k", title=title, created_at=NOW - timedelta(days=age_days)
    )
    db.add(note)
    await db.flush()
    db.add(Delivery(notification_id=note.id, user_id="u", channel="email", status="sent"))
    await db.flush()


async def _left(sf):
    with all_tenants():
        async with sf() as db:
            notes = (await db.execute(tagged(select(Notification)))).scalars().all()
            deliveries = (await db.execute(tagged(select(Delivery)))).scalars().all()
            return (
                sorted((n.tenant_id, n.title) for n in notes),
                len(deliveries),
            )


async def test_prune_deletes_rows_past_retention_and_keeps_newer(db, sf):
    await _note(db, "old", 91)
    await _note(db, "older", 400)
    await _note(db, "new", 89)
    await db.commit()
    assert await prune(db, NOW, 90) == 2
    assert await _left(sf) == ([("default", "new")], 1)


async def test_prune_works_in_batches(db, sf, monkeypatch):
    monkeypatch.setattr(retention, "PRUNE_BATCH", 2)
    for i in range(5):
        await _note(db, f"old{i}", 100)
    await db.commit()
    assert await prune(db, NOW, 90) == 5
    assert await _left(sf) == ([], 0)


@pytest.mark.unbound_tenant
async def test_prune_due_covers_each_tenant_with_the_retention_setting(sf):
    for tenant in ("t1", "t2"):
        with tenant_scope(tenant):
            async with sf() as db:
                await _note(db, "old", 40)
                await _note(db, "new", 20)
                await db.commit()
    runtime = FakeRuntime({})
    runtime.settings = runtime.settings.model_copy(update={"retention_days": 30})

    async def runtime_for(db):
        return runtime

    assert await prune_due(sf, runtime_for=runtime_for, now=NOW) == 2
    assert await _left(sf) == ([("t1", "new"), ("t2", "new")], 2)


@pytest.mark.unbound_tenant
async def test_prune_due_without_a_runtime_deletes_nothing(sf):
    with tenant_scope("t1"):
        async with sf() as db:
            await _note(db, "old", 400)
            await db.commit()

    async def runtime_for(db):
        return None

    assert await prune_due(sf, runtime_for=runtime_for, now=NOW) == 0
    assert await _left(sf) == ([("t1", "old")], 1)
