"""Tests for Events's optional ``simple_module_search`` source."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from sharing.models import Base as SharingBase
from simple_module_core.access.resources import ResourcePrincipal
from sm_events.core import constants
from sm_events.core.search_source import (
    SOURCE_ID,
    build_search_source,
    register_search_source_if_installed,
)
from sm_events.models import Calendar, Event, EventText, RegistrationSeat, Visibility
from sm_events.module import EventsModule
from sm_search.contracts import get_search_source
from sm_search.indexing.service import reindex_source
from sm_search.models import Base as SearchBase
from sm_search.query.engine import search_admin, search_public
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_extra_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)
    await conn.run_sync(SharingBase.metadata.create_all)


def test_registration_is_idempotent() -> None:
    app = FastAPI()
    register_search_source_if_installed(app)
    EventsModule().register_search_sources(app)

    src = get_search_source(app, SOURCE_ID)
    assert src is not None
    assert src.id == "events"
    assert src.read_permissions == (constants.PERM_VIEW, constants.PERM_MANAGE)
    assert src.sql_visibility_filter is not None


async def test_event_extraction_locales_noindex_and_zero_attendee_pii(db: AsyncSession) -> None:
    now = datetime.now(UTC)
    pub_cal = Calendar(
        slug="public-cal",
        name="Public Calendar",
        visibility=Visibility.PUBLIC.value,
        owner_id="alice",
    )
    priv_cal = Calendar(
        slug="private-cal",
        name="Private Calendar",
        visibility=Visibility.PRIVATE.value,
        owner_id="alice",
    )
    db.add_all([pub_cal, priv_cal])
    await db.flush()

    pub_ev = Event(
        uid="ev-pub-1",
        calendar_id=pub_cal.id,
        status="published",
        starts_at=now + timedelta(days=5),
        ends_at=now + timedelta(days=5, hours=2),
        timezone="UTC",
        venue_name="Main Hall",
    )
    noindex_ev = Event(
        uid="ev-noindex-1",
        calendar_id=pub_cal.id,
        status="published",
        starts_at=now + timedelta(days=6),
        ends_at=now + timedelta(days=6, hours=1),
        timezone="UTC",
    )
    priv_ev = Event(
        uid="ev-priv-1",
        calendar_id=priv_cal.id,
        status="published",
        starts_at=now + timedelta(days=7),
        ends_at=now + timedelta(days=7, hours=1),
        timezone="UTC",
    )
    trashed_ev = Event(
        uid="ev-trashed-1",
        calendar_id=pub_cal.id,
        status="published",
        starts_at=now + timedelta(days=8),
        ends_at=now + timedelta(days=8, hours=1),
        timezone="UTC",
        is_deleted=True,
    )
    db.add_all([pub_ev, noindex_ev, priv_ev, trashed_ev])
    await db.flush()

    db.add_all(
        [
            EventText(
                event_id=pub_ev.id,
                locale="en",
                slug="climate-summit",
                title="Climate Summit",
                summary="Annual symposium",
                description="<p>Keynote on <b>renewable energy</b>.</p>",
            ),
            EventText(
                event_id=pub_ev.id,
                locale="de",
                slug="klimagipfel",
                title="Klimagipfel",
                summary="Jahrestagung",
                description="<p>Vortrag zu <b>Energiewende</b>.</p>",
            ),
            EventText(
                event_id=noindex_ev.id,
                locale="en",
                slug="unlisted-workshop",
                title="Unlisted Workshop",
                noindex=True,
            ),
            EventText(
                event_id=priv_ev.id,
                locale="en",
                slug="board-meeting",
                title="Board Meeting",
            ),
            EventText(
                event_id=trashed_ev.id,
                locale="en",
                slug="deleted-event",
                title="Deleted Event",
            ),
            RegistrationSeat(
                event_id=pub_ev.id,
                occurrence_key="2026-12-09T10:00:00Z",
                provider="records",
                target="rsvp",
                holder="attendee-secret-user",
            ),
        ]
    )
    await db.flush()

    src = build_search_source()
    docs = [d async for d in src.iter_documents(db, "default")]
    by_key = {(d.doc_id, d.locale): d for d in docs}

    assert (str(pub_ev.id), "en") in by_key
    assert (str(pub_ev.id), "de") in by_key
    assert (str(noindex_ev.id), "en") in by_key
    assert (str(priv_ev.id), "en") in by_key
    assert (str(trashed_ev.id), "en") not in by_key

    en_doc = by_key[(str(pub_ev.id), "en")]
    assert en_doc.visibility == "public"
    assert en_doc.is_published is True
    assert en_doc.embeddable is True
    assert en_doc.url == "/events/climate-summit"
    assert "renewable energy" in en_doc.body
    assert "<b>" not in en_doc.body
    assert "Main Hall" in en_doc.body
    assert "attendee-secret-user" not in en_doc.body

    de_doc = by_key[(str(pub_ev.id), "de")]
    assert de_doc.url == "/de/events/klimagipfel"

    noindex_doc = by_key[(str(noindex_ev.id), "en")]
    assert noindex_doc.visibility == "private"
    assert noindex_doc.index_in_search is False
    assert noindex_doc.embeddable is False
    assert noindex_doc.url == ""

    assert len(await src.get_document(db, "default", str(pub_ev.id))) == 2
    assert await src.get_document(db, "default", str(trashed_ev.id)) == []


async def test_sql_visibility_filter_enforces_calendar_policy(db: AsyncSession) -> None:
    await _ensure_extra_tables(db)
    now = datetime.now(UTC)
    pub_cal = Calendar(
        slug="pub-cal", name="Pub", visibility=Visibility.PUBLIC.value, owner_id="alice"
    )
    priv_cal = Calendar(
        slug="priv-cal", name="Priv", visibility=Visibility.PRIVATE.value, owner_id="alice"
    )
    db.add_all([pub_cal, priv_cal])
    await db.flush()

    ev_pub = Event(
        uid="u-pub",
        calendar_id=pub_cal.id,
        status="published",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1),
        timezone="UTC",
    )
    ev_priv = Event(
        uid="u-priv",
        calendar_id=priv_cal.id,
        status="published",
        starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=3, hours=1),
        timezone="UTC",
    )
    db.add_all([ev_pub, ev_priv])
    await db.flush()
    db.add_all(
        [
            EventText(event_id=ev_pub.id, locale="en", slug="summit-pub", title="Summit Public"),
            EventText(event_id=ev_priv.id, locale="en", slug="summit-priv", title="Summit Private"),
        ]
    )
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)

    # Public search sees only the public calendar event.
    pub_resp = await search_public(db, "default", "Summit", [src], locale="en")
    assert [h.doc_id for h in pub_resp.hits] == [str(ev_pub.id)]

    # Stranger with events.view sees public event only (zero facet leakage).
    bob = ResourcePrincipal(user_id="bob", permissions=frozenset({constants.PERM_VIEW}))
    bob_resp = await search_admin(db, "default", "Summit", [src], {constants.PERM_VIEW}, bob)
    assert [h.doc_id for h in bob_resp.hits] == [str(ev_pub.id)]
    assert [(f.source_id, f.count) for f in bob_resp.facets] == [(SOURCE_ID, 1)]

    # Owner alice sees both.
    alice = ResourcePrincipal(user_id="alice", permissions=frozenset({constants.PERM_VIEW}))
    alice_resp = await search_admin(db, "default", "Summit", [src], {constants.PERM_VIEW}, alice)
    assert alice_resp.total == 2

    # Manager sees both.
    mgr = ResourcePrincipal(user_id="carol", permissions=frozenset({constants.PERM_MANAGE}))
    mgr_resp = await search_admin(db, "default", "Summit", [src], {constants.PERM_MANAGE}, mgr)
    assert mgr_resp.total == 2
