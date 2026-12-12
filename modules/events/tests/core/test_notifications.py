"""Tests for Events optional notifications integration: kinds, locales, registration, fallbacks."""

from __future__ import annotations

import builtins
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sm_events.contracts import registration as reg_contract
from sm_events.core import constants, notifications
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Base as EventsBase
from sm_events.models import Calendar, Event, EventText
from sm_events.models.enums import EventStatus, Visibility
from sm_events.module import EventsModule
from sm_notifications.contracts import get_kind
from sm_notifications.models import Base as NotificationsBase
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import _extra_metadata, _pg

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_events" / "locales"
START = datetime(2027, 6, 15, 14, 0, tzinfo=UTC)
NOW = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)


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


async def _seed_public_event(
    db: AsyncSession,
    *,
    tenant: str = "default",
    capacity: int | None = 10,
    cancelled: bool = False,
) -> Event:
    with tenant_scope(tenant):
        cal = Calendar(
            name="Public",
            slug=f"pub-{uuid.uuid4().hex[:8]}",
            visibility=Visibility.PUBLIC.value,
            owner_id="owner-1",
            default_timezone="UTC",
        )
        db.add(cal)
        await db.flush()
        event = Event(
            calendar_id=cal.id,
            uid=f"{uuid.uuid4()}@test",
            status=EventStatus.PUBLISHED.value,
            published_at=NOW,
            starts_at=START,
            ends_at=START + timedelta(hours=2),
            timezone="UTC",
            cancelled=cancelled,
            registration_mode=constants.REGISTRATION_MODE_BUILTIN,
            registration_provider="records:registration",
            registration_target="rsvp",
            registration_capacity=capacity,
        )
        db.add(event)
        await db.flush()
        db.add(
            EventText(event_id=event.id, locale="en", title="Summer Summit", slug="summer-summit")
        )
        await db.flush()
    return event


def _locale_lookup(data: dict[str, Any], key: str) -> Any:
    """Resolve a dotted locale key (excluding the leading namespace)."""
    node: Any = data
    for part in key.split(".")[1:]:
        node = node[part]
    return node


def test_kinds_registered_and_locale_keys_exist():
    assert notifications.register_notification_kinds() is True
    assert constants.MODULE_NOTIFICATIONS in EventsModule.meta.optional_depends_on

    en = json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
    de = json.loads((LOCALES_DIR / "de.json").read_text(encoding="utf-8"))

    expected = [
        (constants.NOTIF_KIND_REGISTRATION_CONFIRMED, False),
        (constants.NOTIF_KIND_EVENT_CHANGED, True),
        (constants.NOTIF_KIND_EVENT_CANCELLED, False),
    ]
    for kind_key, digestible in expected:
        spec = get_kind(kind_key)
        assert spec.key == kind_key
        assert spec.label_key is not None
        assert spec.digestible is digestible
        en_val = _locale_lookup(en, spec.label_key)
        de_val = _locale_lookup(de, spec.label_key)
        assert isinstance(en_val, str) and en_val.strip()
        assert isinstance(de_val, str) and de_val.strip()


async def test_registration_confirmed_notifies_authenticated_user(notif_db: AsyncSession):
    event = await _seed_public_event(notif_db)
    admission = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="holder-1",
        now=NOW,
        locale="en",
        user_id="user-42",
    )
    assert admission.admitted is True

    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    note = rows[0]
    assert note.user_id == "user-42"
    assert note.kind == constants.NOTIF_KIND_REGISTRATION_CONFIRMED
    assert "Summer Summit" in note.title
    assert note.link is not None
    assert note.link.startswith("/events/summer-summit")
    assert "://" not in note.link
    assert note.dedupe_key is not None


async def test_registration_confirmed_skips_anonymous_and_idempotent_repeat(notif_db: AsyncSession):
    event = await _seed_public_event(notif_db)
    anon = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="holder-anon",
        now=NOW,
        locale="en",
        user_id=None,
    )
    assert anon.admitted is True
    assert (await notif_db.execute(select(Notification))).scalars().all() == []

    # First admit for authenticated user notifies once; idempotent re-admit does not duplicate.
    for _ in range(2):
        res = await reg_contract.admit(
            notif_db,
            tenant_id="default",
            event_id=event.id,
            occurrence_key=str(event.id),
            provider="records:registration",
            target="rsvp",
            holder="holder-auth",
            now=NOW,
            locale="en",
            user_id="user-7",
        )
        assert res.admitted is True
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1


async def test_registration_refused_sends_no_notification(notif_db: AsyncSession):
    event = await _seed_public_event(notif_db, capacity=1)
    first = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="h1",
        now=NOW,
        user_id=None,
    )
    assert first.admitted is True
    full = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="h2",
        now=NOW,
        user_id="user-late",
    )
    assert full.admitted is False
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


async def test_graceful_noop_when_notifications_missing(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    real_import = builtins.__import__

    def _block_notifications(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("sm_notifications not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_notifications)
    assert notifications.register_notification_kinds() is False

    event = await _seed_public_event(notif_db)
    admission = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="holder-missing",
        now=NOW,
        locale="en",
        user_id="user-1",
    )
    assert admission.admitted is True


async def test_graceful_noop_when_notify_raises(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    import sm_notifications.contracts as notif_contracts

    async def _boom(*args: Any, **kwargs: Any) -> list[uuid.UUID]:
        raise RuntimeError("notification backend down")

    monkeypatch.setattr(notif_contracts, "notify", _boom)
    event = await _seed_public_event(notif_db)
    admission = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="holder-boom",
        now=NOW,
        locale="en",
        user_id="user-1",
    )
    assert admission.admitted is True
    assert (await notif_db.execute(select(Notification))).scalars().all() == []
