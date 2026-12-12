"""Tests for Events optional notifications integration: kinds, registration, and fallbacks."""

from __future__ import annotations

import builtins
import json
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sm_events.contracts import registration as reg_contract
from sm_events.core import constants, notifications
from sm_events.module import EventsModule
from sm_notifications.contracts import get_kind
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.core._notif_helpers import NOW, START, open_notif_db, seed_event

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_events" / "locales"


@pytest_asyncio.fixture
async def notif_db() -> Any:
    async with open_notif_db() as session:
        yield session


def _locale_lookup(data: dict[str, Any], key: str) -> Any:
    node: Any = data
    for part in key.split(".")[1:]:
        node = node[part]
    return node


def test_kinds_registered_and_locale_keys_exist():
    assert notifications.register_notification_kinds() is True
    assert constants.MODULE_NOTIFICATIONS in EventsModule.meta.optional_depends_on
    en = json.loads((LOCALES_DIR / "en.json").read_text(encoding="utf-8"))
    de = json.loads((LOCALES_DIR / "de.json").read_text(encoding="utf-8"))
    for kind_key, digestible in (
        (constants.NOTIF_KIND_REGISTRATION_CONFIRMED, False),
        (constants.NOTIF_KIND_EVENT_CHANGED, True),
        (constants.NOTIF_KIND_EVENT_CANCELLED, False),
    ):
        spec = get_kind(kind_key)
        assert spec.key == kind_key and spec.label_key is not None and spec.digestible is digestible
        assert _locale_lookup(en, spec.label_key).strip()
        assert _locale_lookup(de, spec.label_key).strip()


def test_register_kinds_catches_conflict_errors(monkeypatch: pytest.MonkeyPatch):
    import sm_notifications.contracts as notif_contracts

    def _boom(_kind: Any) -> None:
        raise ValueError("kind conflict")

    monkeypatch.setattr(notif_contracts, "register_kind", _boom)
    assert notifications.register_notification_kinds() is False


async def test_registration_confirmed_notifies_and_localizes(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    from sm_events.core import locales as event_locales

    monkeypatch.setattr(event_locales, "supported", lambda: ("en", "de"))
    event = await seed_event(notif_db, registration=True, de_title="Sommer-Gipfel")
    admission = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="holder-1",
        now=NOW,
        locale="de",
        user_id="user-42",
    )
    assert admission.admitted is True
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    note = rows[0]
    assert note.user_id == "user-42"
    assert note.kind == constants.NOTIF_KIND_REGISTRATION_CONFIRMED
    assert "Anmeldung bestätigt" in note.title
    assert "Sommer-Gipfel" in note.title
    assert note.link is not None and note.link.startswith("/de/events/team-sync-de")
    assert "://" not in note.link


async def test_registration_confirmed_skips_anonymous_and_idempotent_repeat(notif_db: AsyncSession):
    event = await seed_event(notif_db, registration=True)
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
    assert len((await notif_db.execute(select(Notification))).scalars().all()) == 1


async def test_registration_release_and_readmit_notifies_again(notif_db: AsyncSession):
    event = await seed_event(notif_db, registration=True)
    for _ in range(2):
        res = await reg_contract.admit(
            notif_db,
            tenant_id="default",
            event_id=event.id,
            occurrence_key=str(event.id),
            provider="records:registration",
            target="rsvp",
            holder="holder-re",
            now=NOW,
            locale="en",
            user_id="user-re",
        )
        assert res.admitted is True
        await reg_contract.release(
            notif_db, tenant_id="default", provider="records:registration", holders=["holder-re"]
        )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 2
    assert rows[0].dedupe_key != rows[1].dedupe_key


async def test_registration_locale_none_preserves_recurring_occurrence(notif_db: AsyncSession):
    event = await seed_event(notif_db, registration=True, rrule="FREQ=WEEKLY;COUNT=3")
    second_occ = START + timedelta(days=7)
    occ_key = f"{event.id}:{second_occ.strftime(constants.OCCURRENCE_KEY_STAMP)}"
    res = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=occ_key,
        provider="records:registration",
        target="rsvp",
        holder="h-rec",
        now=NOW,
        locale=None,
        user_id="user-rec",
    )
    assert res.admitted is True and res.event is None
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].link == f"/events/team-sync?date={second_occ.date().isoformat()}"
    assert "(" in (rows[0].body or "")


async def test_registration_user_id_validation_and_canonicalization(notif_db: AsyncSession):
    event = await seed_event(notif_db, registration=True)
    for bad in (" user-1", "user-1 ", "", "   ", 12345):
        with pytest.raises(ValueError):
            await reg_contract.admit(
                notif_db,
                tenant_id="default",
                event_id=event.id,
                occurrence_key=str(event.id),
                provider="records:registration",
                target="rsvp",
                holder="h-bad",
                now=NOW,
                user_id=bad,  # type: ignore[arg-type]
            )
    raw_uuid = uuid.uuid4()
    res = await reg_contract.admit(
        notif_db,
        tenant_id="default",
        event_id=event.id,
        occurrence_key=str(event.id),
        provider="records:registration",
        target="rsvp",
        holder="h-uuid",
        now=NOW,
        user_id=raw_uuid.hex.upper(),
    )
    assert res.admitted is True
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1 and rows[0].user_id == str(raw_uuid)


async def test_registration_refused_sends_no_notification(notif_db: AsyncSession):
    event = await seed_event(notif_db, registration=True, capacity=1)
    assert (
        await reg_contract.admit(
            notif_db,
            tenant_id="default",
            event_id=event.id,
            occurrence_key=str(event.id),
            provider="records:registration",
            target="rsvp",
            holder="h1",
            now=NOW,
        )
    ).admitted is True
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


async def test_graceful_noop_when_unmounted_missing_or_failing(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    event = await seed_event(notif_db, registration=True)

    class _FakeApp:
        state = SimpleNamespace(
            sm=SimpleNamespace(modules=[SimpleNamespace(meta=SimpleNamespace(name="Events"))])
        )

    fake_app = _FakeApp()
    notifications.configure_app(fake_app)
    try:
        assert notifications.notifications_available() is False
        res = await reg_contract.admit(
            notif_db,
            tenant_id="default",
            event_id=event.id,
            occurrence_key=str(event.id),
            provider="records:registration",
            target="rsvp",
            holder="h-unmounted",
            now=NOW,
            locale="en",
            user_id="user-1",
        )
        assert res.admitted is True
        assert (await notif_db.execute(select(Notification))).scalars().all() == []
    finally:
        notifications.configure_app(None)

    real_import = builtins.__import__

    def _block(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("sm_notifications not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block)
    assert notifications.register_notification_kinds() is False
    assert notifications.notifications_available() is False
