"""Tests for Events change and cancellation notifications (patch, overrides, tenancy, dedupe)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.access.resources import ResourcePrincipal
from sm_events.content.events_write import update_event
from sm_events.content.overrides import set_override
from sm_events.core import constants, notifications
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Base as EventsBase
from sm_events.models import Calendar, Event, EventFollow, EventText
from sm_events.models.enums import EventStatus, OverrideKind, Visibility
from sm_events.web.schemas.events_in import EventPatch
from sm_events.web.schemas.overrides import OverrideIn
from sm_notifications.models import Base as NotificationsBase
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import _extra_metadata, _pg

START = datetime(2027, 7, 1, 10, 0, tzinfo=UTC)
NOW = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
MANAGER = ResourcePrincipal(
    user_id="manager-1",
    permissions=frozenset(
        {constants.PERM_VIEW, constants.PERM_EDIT, constants.PERM_PUBLISH, constants.PERM_MANAGE}
    ),
)


@pytest_asyncio.fixture
async def notif_db() -> Any:
    """In-memory DB with both Events and Notifications tables."""
    state = await _pg.make_db_state(
        EventsBase.metadata, NotificationsBase.metadata, *_extra_metadata()
    )
    try:
        async with state.session_factory() as session:
            yield session
    finally:
        await state.engine.dispose()


async def _seed_event(
    db: AsyncSession,
    *,
    tenant: str = "default",
    status: str = EventStatus.PUBLISHED.value,
    visibility: str = Visibility.PUBLIC.value,
    rrule: str | None = None,
    followers: tuple[str, ...] = (),
) -> Event:
    with tenant_scope(tenant):
        cal = Calendar(
            name="Cal",
            slug=f"cal-{uuid.uuid4().hex[:8]}",
            visibility=visibility,
            owner_id="manager-1",
            default_timezone="UTC",
        )
        db.add(cal)
        await db.flush()
        event = Event(
            calendar_id=cal.id,
            uid=f"{uuid.uuid4()}@test",
            status=status,
            published_at=NOW if status == EventStatus.PUBLISHED.value else None,
            starts_at=START,
            ends_at=START + timedelta(hours=1),
            timezone="UTC",
            rrule=rrule,
            recurrence_until=(START + timedelta(days=30)) if rrule else None,
            venue_name="Room A",
        )
        db.add(event)
        await db.flush()
        db.add(EventText(event_id=event.id, locale="en", title="Team Sync", slug="team-sync"))
        for uid in followers:
            # Add two lead times for the first follower to verify deduplication across leads.
            db.add(
                EventFollow(
                    event_id=event.id, user_id=uid, lead_minutes=60, locale="en", created_at=NOW
                )
            )
            db.add(
                EventFollow(
                    event_id=event.id, user_id=uid, lead_minutes=1440, locale="en", created_at=NOW
                )
            )
        await db.flush()
    return event


async def test_published_event_changed_notifies_distinct_followers(notif_db: AsyncSession):
    event = await _seed_event(notif_db, followers=("alice", "bob"))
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
    event = await _seed_event(
        notif_db, visibility=Visibility.INTERNAL.value, followers=("alice",)
    )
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
    event = await _seed_event(notif_db, status=EventStatus.DRAFT.value, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="New Venue", cancelled=True),
        locales=("en",),
    )
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


async def test_published_event_cancelled_sends_cancelled_kind(notif_db: AsyncSession):
    event = await _seed_event(notif_db, followers=("alice",))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, cancelled=True),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].kind == constants.NOTIF_KIND_EVENT_CANCELLED
    assert "cancelled" in rows[0].title.lower()
    assert rows[0].link == "/events/team-sync"


async def test_recurring_occurrence_override_changed_and_cancelled(notif_db: AsyncSession):
    event = await _seed_event(
        notif_db, rrule="FREQ=WEEKLY;COUNT=3", followers=("alice",)
    )
    second_occ = START + timedelta(days=7)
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
        ),
    )
    await notif_db.refresh(event)
    third_occ = START + timedelta(days=14)
    await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=third_occ,
            kind=OverrideKind.CANCELLED.value,
        ),
    )
    rows = (
        (await notif_db.execute(select(Notification).order_by(Notification.created_at)))
        .scalars()
        .all()
    )
    assert len(rows) == 2
    assert {r.kind for r in rows} == {
        constants.NOTIF_KIND_EVENT_CHANGED,
        constants.NOTIF_KIND_EVENT_CANCELLED,
    }
    for note in rows:
        assert note.link is not None and note.link.startswith("/events/team-sync?date=")


async def test_dedupe_key_prevents_duplicate_change_notifications(notif_db: AsyncSession):
    event = await _seed_event(notif_db, followers=("alice",))
    assert await notifications.notify_event_changed(notif_db, event=event, changed={"venue_name"})
    assert await notifications.notify_event_changed(notif_db, event=event, changed={"venue_name"})
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1


@pytest.mark.unbound_tenant
async def test_tenant_isolation_for_event_notifications(notif_db: AsyncSession):
    event_a = await _seed_event(notif_db, tenant="tenant-a", followers=("user-a",))
    _event_b = await _seed_event(notif_db, tenant="tenant-b", followers=("user-b",))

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
