"""Slugs resolve through the public gate, stamps preserve the original occurrence after a move."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sm_events.contracts.registration import resolve_public
from sm_events.models import EventText
from sqlalchemy import select

from tests.registration.support import SECOND, moved, one_off, override, series


async def ref(db, cal, event, occurrence="", locale="en", **over):
    text = (
        (await db.execute(select(EventText).where(EventText.event_id == event.id)))
        .scalars()
        .first()
    )
    return await resolve_public(
        db,
        tenant_id="default",
        calendar_slug=cal.slug,
        event_slug=text.slug,
        occurrence=occurrence,
        locale=locale,
        **over,
    )


async def test_one_off_resolves_only_current_slugs_and_locale(db, cal):
    event = await one_off(db, cal)
    assert await ref(db, cal, event) == (event.id, str(event.id))
    assert await ref(db, cal, event, "20260701T080000Z") is None
    assert await ref(db, cal, event, locale="de") is None
    text = (
        (await db.execute(select(EventText).where(EventText.event_id == event.id)))
        .scalars()
        .first()
    )
    old = text.slug
    text.slug = "renamed"
    await db.flush()
    assert (
        await resolve_public(
            db,
            tenant_id="default",
            calendar_slug=cal.slug,
            event_slug=old,
            occurrence="",
            locale="en",
        )
        is None
    )


@pytest.mark.parametrize("kind", ["moved", "cancelled", "skipped"])
async def test_series_stamp_uses_original_start(db, cal, kind):
    event = await series(db, cal)
    if kind == "moved":
        await moved(db, event, SECOND + timedelta(days=1))
    else:
        await override(db, event, kind)
    stamp = "20260708T080000Z"
    expected = None if kind == "skipped" else (event.id, f"{event.id}:{stamp}")
    assert await ref(db, cal, event, stamp) == expected
    assert await ref(db, cal, event) is None
    assert await ref(db, cal, event, "not-a-stamp") is None
