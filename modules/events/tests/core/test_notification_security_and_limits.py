"""Security, localization, failure-isolation, and boundary tests for Events notifications."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.access.resources import ResourcePrincipal
from sm_events.content.events_write import update_event
from sm_events.content.overrides import clear_override, set_override
from sm_events.core import _notification_format as fmt
from sm_events.core import constants, notification_recipients, notifications
from sm_events.models.enums import OverrideKind, Visibility
from sm_events.web.schemas.events_in import EventPatch
from sm_events.web.schemas.overrides import OverrideIn
from sm_notifications.models import Notification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.core._notif_helpers import MANAGER, START, allow_all_viewers, open_notif_db, seed_event


@pytest_asyncio.fixture
async def notif_db() -> Any:
    async with open_notif_db() as session:
        yield session


async def test_private_event_excludes_revoked_and_no_view_followers(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    allow_all_viewers(
        monkeypatch,
        overrides={
            "manager-1": MANAGER,
            "revoked": ResourcePrincipal(
                user_id="revoked", permissions=frozenset({constants.PERM_VIEW})
            ),
            "no-view": ResourcePrincipal(user_id="no-view", permissions=frozenset()),
            "missing": None,
        },
    )
    event = await seed_event(
        notif_db,
        visibility=Visibility.PRIVATE.value,
        followers=("manager-1", "revoked", "no-view", "missing"),
    )
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Secret Room"),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert [r.user_id for r in rows] == ["manager-1"]


async def test_disabled_user_filtered_before_delivery(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    allow_all_viewers(monkeypatch)

    async def _only_alice(_db: Any, candidates: list[str]) -> list[str]:
        return [u for u in candidates if u == "alice"]

    monkeypatch.setattr(notification_recipients, "_filter_active_users", _only_alice)
    event = await seed_event(notif_db, followers=("alice", "disabled-bob"))
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Room C"),
        locales=("en",),
    )
    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert [r.user_id for r in rows] == ["alice"]


async def test_follower_localization_groups_en_and_de(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    from sm_events.core import locales as event_locales

    monkeypatch.setattr(event_locales, "supported", lambda: ("en", "de"))
    allow_all_viewers(monkeypatch)
    event = await seed_event(
        notif_db,
        followers={"alice": "en", "hans": "de-AT"},
        de_title="Team-Abstimmung",
    )
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Room D"),
        locales=("en", "de"),
    )
    rows = {r.user_id: r for r in (await notif_db.execute(select(Notification))).scalars().all()}
    assert set(rows) == {"alice", "hans"}
    assert rows["alice"].title == "Event updated: Team Sync"
    assert "location" in (rows["alice"].body or "")
    assert rows["alice"].link == "/events/team-sync"

    assert rows["hans"].title == "Veranstaltung aktualisiert: Team-Abstimmung"
    assert "Ort" in (rows["hans"].body or "")
    assert rows["hans"].link == "/de/events/team-sync-de"


async def test_preparation_failure_does_not_roll_back_event_write(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    allow_all_viewers(monkeypatch)

    async def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("preparation exploded")

    monkeypatch.setattr(notifications, "texts_of", _boom)
    event = await seed_event(notif_db, followers=("alice",))
    updated = await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Committed Room"),
        locales=("en",),
    )
    assert updated.venue_name == "Committed Room"
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


async def test_principal_sql_error_does_not_abort_event_write(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    from sqlalchemy import text as sa_text

    async def _bad_sql(db: Any, _user_id: str, _tenant_id: str) -> Any:
        await db.execute(sa_text("SELECT * FROM nonexistent_table_for_test"))
        return None

    monkeypatch.setattr(notification_recipients, "principal_for", _bad_sql)
    event = await seed_event(notif_db, followers=("alice",))
    updated = await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, venue_name="Safe Room"),
        locales=("en",),
    )
    await notif_db.commit()
    assert updated.venue_name == "Safe Room"
    assert (await notif_db.execute(select(Notification))).scalars().all() == []


@pytest.mark.parametrize("count", [499, 500, 501])
async def test_follower_batch_boundaries(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession, count: int
):
    allow_all_viewers(monkeypatch)
    calls: list[int] = []

    async def _capture(_db: Any, *, recipients: list[str], **_kwargs: Any) -> list[str]:
        calls.append(len(recipients))
        return ["ok"]

    import sm_notifications.contracts as notif_contracts

    monkeypatch.setattr(notif_contracts, "notify", _capture)
    followers = tuple(f"u-{i:04d}" for i in range(count))
    event = await seed_event(notif_db, followers=followers)
    assert (
        await notifications.notify_event_changed(notif_db, event=event, changed={"venue_name"})
        is True
    )
    assert sum(calls) == count
    assert all(1 <= size <= fmt.MAX_RECIPIENTS for size in calls)
    assert len(calls) == (1 if count <= 500 else 2)


def test_clean_and_dedupe_key_boundaries():
    assert len(fmt.clean("a" * 200, fmt.MAX_TITLE)) == 200
    assert len(fmt.clean("a" * 201, fmt.MAX_TITLE)) == 200
    assert fmt.clean("hi\0there", fmt.MAX_TITLE) == "hithere"
    assert len(fmt.clean("b" * 2000, fmt.MAX_BODY)) == 2000
    assert len(fmt.clean("b" * 2001, fmt.MAX_BODY)) == 2000

    assert len(fmt.dedupe_key("x" * 127)) == 127
    assert len(fmt.dedupe_key("x" * 128)) == 128
    k1 = fmt.dedupe_key("x" * 129 + "a")
    k2 = fmt.dedupe_key("x" * 129 + "b")
    assert len(k1) == fmt.MAX_DEDUPE_KEY and len(k2) == fmt.MAX_DEDUPE_KEY
    assert k1 != k2 and k1 == fmt.dedupe_key("x" * 129 + "a")


async def test_clearing_override_on_cancelled_series_and_coordinate_patch(
    monkeypatch: pytest.MonkeyPatch, notif_db: AsyncSession
):
    from sm_events.core import locales as event_locales

    monkeypatch.setattr(event_locales, "supported", lambda: ("en", "de"))
    allow_all_viewers(monkeypatch)
    event = await seed_event(
        notif_db,
        rrule="FREQ=WEEKLY;COUNT=3",
        followers={"alice": "en", "hans": "de"},
        de_title="Team-Abstimmung",
    )
    occ = START + timedelta(days=7)
    noop_move = await set_override(
        notif_db,
        MANAGER,
        event.id,
        OverrideIn(
            expected_revision=event.revision,
            original_start=occ,
            kind=OverrideKind.MOVED.value,
            start="2027-07-08T10:00",
            end="2027-07-08T11:00",
        ),
    )
    await notif_db.refresh(event)
    await clear_override(notif_db, MANAGER, event.id, noop_move.id, event.revision)
    assert (await notif_db.execute(select(Notification))).scalars().all() == []

    await notif_db.refresh(event)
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
    rows = {r.user_id: r for r in (await notif_db.execute(select(Notification))).scalars().all()}
    assert rows["alice"].title == f"Occurrence cancelled ({occ.date().isoformat()}): Team Sync"
    assert rows["hans"].title == f"Termin abgesagt ({occ.date().isoformat()}): Team-Abstimmung"
    for loc in ("en", "de"):
        long_t = fmt.clean(
            fmt.follower_title(
                "cancelled_title", "X" * 300, event=event, locale=loc, original_start=occ
            ),
            fmt.MAX_TITLE,
        )
        assert occ.date().isoformat() in long_t and len(long_t) == fmt.MAX_TITLE

    await notif_db.refresh(event)
    await update_event(
        notif_db,
        MANAGER,
        event.id,
        EventPatch(expected_revision=event.revision, cancelled=True),
        locales=("en", "de"),
    )
    before_clear = len((await notif_db.execute(select(Notification))).scalars().all())
    await notif_db.refresh(event)
    await clear_override(notif_db, MANAGER, event.id, cancelled.id, event.revision)
    assert len((await notif_db.execute(select(Notification))).scalars().all()) == before_clear

    geo_event = await seed_event(notif_db, followers=("alice",), slug="geo-sync")
    await update_event(
        notif_db,
        MANAGER,
        geo_event.id,
        EventPatch(expected_revision=geo_event.revision, latitude=48.2082, longitude=16.3738),
        locales=("en",),
    )
    geo_rows = [
        r
        for r in (await notif_db.execute(select(Notification))).scalars().all()
        if r.dedupe_key and str(geo_event.id) in r.dedupe_key
    ]
    assert len(geo_rows) == 1 and "location" in (geo_rows[0].body or "")
