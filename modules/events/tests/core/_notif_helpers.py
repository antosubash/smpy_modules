"""Shared test fixtures and seeders for Events notification tests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from simple_module_core.access.principals import PRINCIPALS_KEY
from simple_module_core.access.resources import ResourcePrincipal
from sm_events.core import constants, notification_recipients
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Base as EventsBase
from sm_events.models import Calendar, Event, EventFollow, EventText
from sm_events.models.enums import EventStatus, Visibility
from sm_notifications.models import Base as NotificationsBase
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
VIEWER_PERMS = frozenset({constants.PERM_VIEW})


@asynccontextmanager
async def open_notif_db(*, multi_tenant: bool = False) -> AsyncIterator[AsyncSession]:
    """In-memory DB with Events and Notifications tables."""
    state = await _pg.make_db_state(
        EventsBase.metadata, NotificationsBase.metadata, *_extra_metadata()
    )
    try:
        async with state.session_factory() as session:
            session.info[PRINCIPALS_KEY] = SimpleNamespace(multi_tenant=multi_tenant)
            yield session
    finally:
        await state.engine.dispose()


def allow_all_viewers(
    monkeypatch: pytest.MonkeyPatch,
    overrides: Mapping[str, ResourcePrincipal | None] | None = None,
) -> None:
    """Stub ``principal_for`` to grant ``events.view`` unless overridden per user."""

    async def _fake_principal(_db: Any, user_id: str, _tenant: str) -> ResourcePrincipal | None:
        if overrides is not None and user_id in overrides:
            return overrides[user_id]
        return ResourcePrincipal(user_id=user_id, permissions=VIEWER_PERMS)

    monkeypatch.setattr(notification_recipients, "principal_for", _fake_principal)


async def seed_event(
    db: AsyncSession,
    *,
    tenant: str = "default",
    status: str = EventStatus.PUBLISHED.value,
    visibility: str = Visibility.PUBLIC.value,
    rrule: str | None = None,
    followers: tuple[str, ...] | Mapping[str, str] = (),
    slug: str = "team-sync",
    de_title: str | None = None,
    registration: bool = False,
    capacity: int | None = 10,
    cancelled: bool = False,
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
            cancelled=cancelled,
            registration_mode=(constants.REGISTRATION_MODE_BUILTIN if registration else "none"),
            registration_provider=("records:registration" if registration else None),
            registration_target=("rsvp" if registration else None),
            registration_capacity=(capacity if registration else None),
        )
        db.add(event)
        await db.flush()
        db.add(EventText(event_id=event.id, locale="en", title="Team Sync", slug=slug))
        if de_title is not None:
            db.add(EventText(event_id=event.id, locale="de", title=de_title, slug=f"{slug}-de"))
        items = (
            followers.items() if isinstance(followers, Mapping) else [(u, "en") for u in followers]
        )
        for uid, loc in items:
            db.add(
                EventFollow(
                    event_id=event.id, user_id=uid, lead_minutes=60, locale=loc, created_at=NOW
                )
            )
            db.add(
                EventFollow(
                    event_id=event.id, user_id=uid, lead_minutes=1440, locale=loc, created_at=NOW
                )
            )
        await db.flush()
    return event
