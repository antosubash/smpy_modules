"""Security & lifecycle regression tests for Events' ``simple_module_search`` source."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sharing.models import Base as SharingBase
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.eventing.events import EventBus
from sm_events.calendar import calendars as calendar_service
from sm_events.content import events_trash, events_write
from sm_events.content._core import apply_patch, create_core
from sm_events.contracts.events import EventPublished
from sm_events.core import constants
from sm_events.core.search_source import SOURCE_ID, build_search_source
from sm_events.models import Calendar, Event, EventText, Visibility
from sm_events.module import EventsModule
from sm_events.web.endpoints.public import _urls as public_urls
from sm_events.web.schemas.events_in import EventCreate, EventPatch, TimesIn
from sm_events.web.schemas.texts import TextIn
from sm_search.indexing.service import drain_outbox, reindex_source
from sm_search.models import Base as SearchBase
from sm_search.models.outbox import SearchOutboxRow
from sm_search.query.engine import search_admin, search_public
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def _ensure_extra_tables(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(SearchBase.metadata.create_all)
    await conn.run_sync(SharingBase.metadata.create_all)


async def test_draft_events_never_leak_to_viewers(db: AsyncSession) -> None:
    """Finding #1: events.view-only user sees published events, 0 hits/facets for drafts."""
    await _ensure_extra_tables(db)
    now = datetime.now(UTC)
    pub_cal = Calendar(
        slug="pub-draft-test",
        name="Pub Draft Test",
        visibility=Visibility.PUBLIC.value,
        owner_id="alice",
    )
    db.add(pub_cal)
    await db.flush()

    ev_pub = Event(
        uid="u-pub-d",
        calendar_id=pub_cal.id,
        status="published",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1),
        timezone="UTC",
    )
    ev_draft = Event(
        uid="u-draft-d",
        calendar_id=pub_cal.id,
        status="draft",
        starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=3, hours=1),
        timezone="UTC",
    )
    db.add_all([ev_pub, ev_draft])
    await db.flush()
    db.add_all(
        [
            EventText(event_id=ev_pub.id, locale="en", slug="pub-ev", title="Solstice Live"),
            EventText(
                event_id=ev_draft.id, locale="en", slug="draft-ev", title="Solstice Secret Draft"
            ),
        ]
    )
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)

    viewer = ResourcePrincipal(user_id="bob", permissions=frozenset({constants.PERM_VIEW}))
    v_resp = await search_admin(db, "default", "Solstice", [src], {constants.PERM_VIEW}, viewer)
    assert [h.doc_id for h in v_resp.hits] == [str(ev_pub.id)]
    assert [(f.source_id, f.count) for f in v_resp.facets] == [(SOURCE_ID, 1)]
    v_secret = await search_admin(
        db, "default", "Secret Draft", [src], {constants.PERM_VIEW}, viewer
    )
    assert v_secret.total == 0
    assert v_secret.facets == ()

    editor = ResourcePrincipal(
        user_id="bob", permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT})
    )
    e_resp = await search_admin(
        db, "default", "Solstice", [src], {constants.PERM_VIEW, constants.PERM_EDIT}, editor
    )
    assert e_resp.total == 2


async def test_calendar_revocation_removes_events_from_public_search(db: AsyncSession) -> None:
    """Finding #5: making a calendar private or trashing it enqueues reindex and hides events."""
    await _ensure_extra_tables(db)
    now = datetime.now(UTC)
    cal = Calendar(
        slug="revokable-cal",
        name="Revokable",
        visibility=Visibility.PUBLIC.value,
        owner_id="alice",
    )
    db.add(cal)
    await db.flush()
    ev = Event(
        uid="u-rev",
        calendar_id=cal.id,
        status="published",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1),
        timezone="UTC",
    )
    db.add(ev)
    await db.flush()
    db.add(EventText(event_id=ev.id, locale="en", slug="rev-ev", title="Revokable Symposium"))
    await db.flush()

    src = build_search_source()
    await reindex_source(db, "default", src)
    assert (await search_public(db, "default", "Revokable", [src], locale="en")).total == 1

    await calendar_service.set_visibility(db, cal, Visibility.PRIVATE)
    await drain_outbox(db, {SOURCE_ID: src}, tenant_id="default")
    assert (await search_public(db, "default", "Revokable", [src], locale="en")).total == 0

    await calendar_service.set_visibility(db, cal, Visibility.PUBLIC)
    await drain_outbox(db, {SOURCE_ID: src}, tenant_id="default")
    assert (await search_public(db, "default", "Revokable", [src], locale="en")).total == 1

    await calendar_service.trash_calendar(db, cal)
    await drain_outbox(db, {SOURCE_ID: src}, tenant_id="default")
    assert (await search_public(db, "default", "Revokable", [src], locale="en")).total == 0


async def test_draft_event_lifecycle_enqueues_outbox(db: AsyncSession) -> None:
    """Finding #9: create/update/trash/restore of draft events enqueue search outbox entries."""
    await _ensure_extra_tables(db)
    now = datetime.now(UTC)
    cal = Calendar(
        slug="draft-cal", name="Drafts", visibility=Visibility.PRIVATE.value, owner_id="alice"
    )
    db.add(cal)
    await db.flush()
    alice = ResourcePrincipal(
        user_id="alice", permissions=frozenset({constants.PERM_VIEW, constants.PERM_EDIT})
    )
    ev = await events_write.create_event(
        db,
        alice,
        EventCreate(
            calendar_id=cal.id,
            times=TimesIn(
                start=(now + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M"),
                end=(now + timedelta(days=4, hours=1)).strftime("%Y-%m-%dT%H:%M"),
                timezone="UTC",
            ),
            texts={"en": TextIn(title="Draft Alpha")},
        ),
        locales=("en",),
    )
    await events_write.update_event(
        db,
        alice,
        ev.id,
        EventPatch(expected_revision=ev.revision, venue_name="Room B"),
        locales=("en",),
    )
    await events_trash.trash_event(db, alice, ev.id, ev.revision)
    await events_trash.restore_event(db, alice, ev.id, ev.revision)

    rows = list(
        (
            await db.execute(
                select(SearchOutboxRow)
                .where(SearchOutboxRow.source_id == SOURCE_ID, SearchOutboxRow.doc_id == str(ev.id))
                .order_by(SearchOutboxRow.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [r.action for r in rows] == ["upsert", "upsert", "delete", "upsert"]


def test_worker_register_event_handlers_registers_when_app_is_none() -> None:
    """Finding #8: worker processes (app=None) still subscribe to domain events."""
    bus = EventBus()
    EventsModule().register_event_handlers(bus, app=None)
    assert bus._emitter.listeners(bus._event_key(EventPublished))


async def test_import_core_writes_enqueue_outbox(db: AsyncSession) -> None:
    """Pass 2 #3: direct create_core / apply_patch (ICS imports) enqueue search upserts."""
    await _ensure_extra_tables(db)
    now = datetime.now(UTC)
    cal = Calendar(
        slug="imp-cal", name="Imports", visibility=Visibility.PUBLIC.value, owner_id="alice"
    )
    db.add(cal)
    await db.flush()
    ev = await create_core(
        db,
        cal,
        EventCreate(
            calendar_id=cal.id,
            times=TimesIn(
                start=(now + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M"),
                end=(now + timedelta(days=5, hours=1)).strftime("%Y-%m-%dT%H:%M"),
                timezone="UTC",
            ),
            texts={"en": TextIn(title="Imported Talk")},
        ),
        actor="alice",
        locales=("en",),
        status="published",
    )
    await apply_patch(
        db,
        "alice",
        ev,
        EventPatch(expected_revision=ev.revision, venue_name="Auditorium"),
        ("en",),
    )
    rows = list(
        (
            await db.execute(
                select(SearchOutboxRow)
                .where(SearchOutboxRow.source_id == SOURCE_ID, SearchOutboxRow.doc_id == str(ev.id))
                .order_by(SearchOutboxRow.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert [r.action for r in rows] == ["upsert", "upsert"]


async def test_event_url_uses_configured_public_prefix(db: AsyncSession) -> None:
    """Pass 2 #4: custom EventsSettings public_prefix (e.g. /agenda) is used in indexed URLs."""
    now = datetime.now(UTC)
    cal = Calendar(
        slug="agenda-cal", name="Agenda", visibility=Visibility.PUBLIC.value, owner_id="alice"
    )
    db.add(cal)
    await db.flush()
    ev = Event(
        uid="u-agenda",
        calendar_id=cal.id,
        status="published",
        starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1),
        timezone="UTC",
    )
    db.add(ev)
    await db.flush()
    db.add(EventText(event_id=ev.id, locale="en", slug="town-hall", title="Town Hall"))
    await db.flush()

    prev = public_urls.prefix()
    public_urls.use("/agenda")
    try:
        src = build_search_source()
        docs = await src.get_document(db, "default", str(ev.id))
        assert len(docs) == 1
        assert docs[0].url == "/agenda/town-hall"
    finally:
        public_urls.use(prev)
