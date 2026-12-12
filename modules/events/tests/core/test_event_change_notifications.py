"""Tests for Events change, cancellation, override, import-suppression, and tenant notifications."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from sm_events.content._core import apply_patch
from sm_events.content.events_write import update_event
from sm_events.content.overrides import clear_override, set_override
from sm_events.core import constants, notifications
from sm_events.core.tenancy import tenant_scope
from sm_events.models.enums import EventStatus, OverrideKind, Visibility
from sm_events.web.schemas.events_in import EventPatch
from sm_events.web.schemas.overrides import OverrideIn
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.core._notif_helpers import MANAGER, START, allow_all_viewers, open_notif_db, seed_event


@pytest_asyncio.fixture
async def notif_db(monkeypatch: pytest.MonkeyPatch) -> Any:
    allow_all_viewers(monkeypatch)
    async with open_notif_db() as session:
        yield session


async def test_published_event_changed_notifies_distinct_followers(notif_db: AsyncSession):
    event = await seed_event(notif_db, followers=("alice", "bob"))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Room B"),
        locales=("en",),
    )
    rows = (
        (await notif_db.execute(select(Notification).order_by(Notification.user_id)))
        .scalars()
        .all()
    )
    assert [r.user_id for r in rows] == ["alice", "bob"]
    for note in rows:
        assert note.kind == constants.NOTIF_KIND_EVENT_CHANGED
        assert "Team Sync" in note.title
        assert "location" in (note.body or "")
        assert note.link == "/events/team-sync"
        assert note.dedupe_key is not None


async def test_internal_event_uses_relative_console_link(notif_db: AsyncSession):
    event = await seed_event(notif_db, visibility=Visibility.INTERNAL.value, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Boardroom"),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].link == f"{constants.EDITOR_URL}/{event.id}"
    assert "://" not in (rows[0].link or "")


async def test_draft_event_changes_and_cancellations_do_not_notify(notif_db: AsyncSession):
    event = await seed_event(notif_db, status=EventStatus.DRAFT.value, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="New Venue", cancelled=True),
        locales=("en",),
    )
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


async def test_published_event_cancelled_and_reinstated(notif_db: AsyncSession):
    event = await seed_event(notif_db, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, cancelled=True),
        locales=("en",),
    )
    await notif_db.refresh(event)
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, cancelled=False),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert {r.kind for r in rows} == {
        constants.NOTIF_KIND_EVENT_CANCELLED,
        constants.NOTIF_KIND_EVENT_CHANGED,
    }
    reinstated = next(r for r in rows if r.kind == constants.NOTIF_KIND_EVENT_CHANGED)
    assert "reinstated" in (reinstated.body or "").lower()


async def test_override_note_only_edit_does_not_renotify_and_clear_notifies(notif_db: AsyncSession):
    event = await seed_event(notif_db, rrule="FREQ=WEEKLY;COUNT=3", followers=("alice",))
    second_occ = START + timedelta(days=7)
    moved = await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=second_occ,
            kind=OverrideKind.MOVED.value,
            start="2027-07-09T11:00",
            end="2027-07-09T12:00",
        ),
    )
    await notif_db.refresh(event)
    # Editing only the private note with identical start/end must NOT send a false reschedule.
    await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=second_occ,
            kind=OverrideKind.MOVED.value,
            start="2027-07-09T11:00",
            end="2027-07-09T12:00",
            note="internal room note",
        ),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1

    # Clearing the moved override notifies followers that the original schedule was restored.
    await notif_db.refresh(event)
    await clear_override(notif_db, MANAGER, event.id, moved.id, event.revision)
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 2
    assert any("restored" in (r.body or "").lower() for r in rows)
    assert all(r.link == f"/events/team-sync?date={second_occ.date().isoformat()}" for r in rows)


async def test_override_cancel_and_clear_reinstates(notif_db: AsyncSession):
    event = await seed_event(notif_db, rrule="FREQ=WEEKLY;COUNT=3", followers=("alice",))
    third_occ = START + timedelta(days=14)
    cancelled = await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=third_occ,
            kind=OverrideKind.CANCELLED.value,
        ),
    )
    await notif_db.refresh(event)
    await clear_override(notif_db, MANAGER, event.id, cancelled.id, event.revision)
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert {r.kind for r in rows} == {
        constants.NOTIF_KIND_EVENT_CANCELLED,
        constants.NOTIF_KIND_EVENT_CHANGED,
    }
    changed_row = next(r for r in rows if r.kind == constants.NOTIF_KIND_EVENT_CHANGED)
    assert "reinstated" in (changed_row.body or "").lower()
    assert changed_row.link == f"/events/team-sync?date={third_occ.date().isoformat()}"


async def test_clearing_override_on_cancelled_series_does_not_announce_reinstatement(
    notif_db: AsyncSession,
):
    event = await seed_event(notif_db, rrule="FREQ=WEEKLY;COUNT=3", followers=("alice",))
    occ = START + timedelta(days=7)
    cancelled = await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=occ,
            kind=OverrideKind.CANCELLED.value,
        ),
    )
    await notif_db.refresh(event)
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, cancelled=True),
        locales=("en",),
    )
    before_count = len((await notif_db.execute(select(Notification))).scalars().all())
    await notif_db.refresh(event)
    await clear_override(notif_db, MANAGER, event.id, cancelled.id, event.revision)
    after_count = len((await notif_db.execute(select(Notification))).scalars().all())
    assert after_count == before_count


async def test_coordinate_only_patch_notifies_location_change(notif_db: AsyncSession):
    event = await seed_event(notif_db, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, latitude=48.2082, longitude=16.3738),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].kind == constants.NOTIF_KIND_EVENT_CHANGED
    assert "location" in (rows[0].body or "")


async def test_import_write_and_send_notifications_false_suppresses(notif_db: AsyncSession):
    event = await seed_event(notif_db, followers=("alice",))
    await apply_patch(
        notif_db,
        "manager-1",
        event,
        EventPatch(expected_revision=event.revision, venue_name="Imported Room"),
        locales=("en",),
        send_notifications=False,
    )
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


async def test_dedupe_key_prevents_duplicate_and_returns_false(notif_db: AsyncSession):
    event = await seed_event(notif_db, followers=("alice",))
    assert (
        await notifications.notify_event_changed(notif_db, event=event, changed={"venue_name"})
        is True
    )
    assert (
        await notifications.notify_event_changed(notif_db, event=event, changed={"venue_name"})
        is False
    )
    assert len((await notif_db.execute(select(Notification))).scalars().all()) == 1


@pytest.mark.unbound_tenant
async def test_tenant_isolation_for_event_notifications(monkeypatch: pytest.MonkeyPatch):
    allow_all_viewers(monkeypatch)
    async with open_notif_db(multi_tenant=True) as notif_db:
        from sm_events.core import notification_recipients as recip_mod

        async def _fake_members(_db: Any, tenant_id: str, candidates: list[str]) -> set[str]:
            return {c for c in candidates if c.endswith(tenant_id[-1])}

        monkeypatch.setattr(recip_mod, "_member_subset", _fake_members)
        event_a = await seed_event(notif_db, tenant="tenant-a", followers=("user-a", "intruder-b"))
        await seed_event(notif_db, tenant="tenant-b", followers=("user-b",))

        with tenant_scope("tenant-a"):
            await update_event(
                notif_db,
                MANAGER,
                event_a.id,
                EventPatch(expected_revision=event_a.revision, cancelled=True),
                locales=("en",),
            )
            rows_a = (await notif_db.execute(select(Notification))).scalars().all()
        with tenant_scope("tenant-b"):
            rows_b = (await notif_db.execute(select(Notification))).scalars().all()

        assert len(rows_a) == 1
        assert rows_a[0].user_id == "user-a"
        assert rows_a[0].tenant_id == "tenant-a"
        assert rows_b == []
