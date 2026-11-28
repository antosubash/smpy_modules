"""Public registration references reveal no event UUID and expire when their slugs go away."""

from __future__ import annotations

import uuid

import pytest
from sm_events.core.tenancy import tenant_scope
from sm_events.models import Calendar, Event, EventText
from sqlalchemy import update

from tests.support.registration_http import (
    load_registration,
    reg_links,
    register,
    regs,
    seat_counts,
    seed_event,
)
from tests.support.submissions_http import SUBMISSIONS

pytestmark = pytest.mark.usefixtures("reg_site")


def no_event_id(response, event):
    assert event["event_id"] not in response.text
    assert uuid.UUID(event["event_id"]).hex not in response.text


async def test_panel_submit_and_link_pages_have_no_event_uuid(reg_site):
    event = reg_site.event
    panel = await load_registration(reg_site, event, locale="en")
    assert panel.status_code == 200
    no_event_id(panel, event)
    query = str(panel.request.url)
    assert event["event_id"] not in query
    assert f"calendar={event['calendar_slug']}" in query
    assert f"event={event['event_slug']}" in query
    submitted = await register(reg_site, locale="en")
    assert submitted.status_code == 202
    no_event_id(submitted, event)
    links = reg_links(reg_site.outbox.sent[0])
    for action, params in links.items():
        page = "confirm-registration" if action == "confirm" else action
        for headers in ({}, {"X-Inertia": "true", "X-Inertia-Version": "1.0"}):
            response = await reg_site.get(
                f"/records/submissions/{page}", params=params, headers=headers
            )
            assert response.status_code == 200
            no_event_id(response, event)
        response = await reg_site.post(f"{SUBMISSIONS}/{action}", json={"t": params["t"]})
        assert response.status_code == 200
        no_event_id(response, event)
    assert (await regs(reg_site))[0]["data"]["sm_event_id"] == event["event_id"]


@pytest.mark.parametrize("change", ["event_slug", "calendar_slug", "unpublish", "private", "trash"])
async def test_reference_is_resolved_again_at_submit(reg_site, change):
    event = reg_site.event
    token = (await load_registration(reg_site, event, locale="en")).json()["definition"]["token"]
    with tenant_scope("default"):
        async with reg_site.db_state.session_factory() as db:
            eid = uuid.UUID(event["event_id"])
            cid = uuid.UUID(event["calendar_id"])
            if change == "event_slug":
                await db.execute(
                    update(EventText).where(EventText.event_id == eid).values(slug="renamed")
                )
            elif change == "calendar_slug":
                await db.execute(update(Calendar).where(Calendar.id == cid).values(slug="renamed"))
            elif change == "unpublish":
                await db.execute(update(Event).where(Event.id == eid).values(status="draft"))
            elif change == "private":
                await db.execute(
                    update(Calendar).where(Calendar.id == cid).values(visibility="private")
                )
            else:
                await db.execute(update(Event).where(Event.id == eid).values(is_deleted=True))
            await db.commit()
    assert (await load_registration(reg_site, event, locale="en")).status_code == 404
    response = await register(reg_site, token=token, locale="en")
    assert response.status_code == 400 and response.json()["code"] == "form_expired"
    no_event_id(response, event)
    assert await regs(reg_site) == []
    assert await seat_counts(reg_site) == (0, 0)


async def test_reusing_a_renamed_events_slug_expires_its_token(reg_site):
    event = reg_site.event
    token = (await load_registration(reg_site, event, locale="en")).json()["definition"]["token"]
    other = await seed_event(reg_site.db_state, uid="replacement@x")
    assert other["calendar_id"] == event["calendar_id"]
    with tenant_scope("default"):
        async with reg_site.db_state.session_factory() as db:
            await db.execute(
                update(EventText)
                .where(EventText.event_id == uuid.UUID(event["event_id"]))
                .values(slug="renamed")
            )
            await db.execute(
                update(EventText)
                .where(EventText.event_id == uuid.UUID(other["event_id"]))
                .values(slug=event["event_slug"])
            )
            await db.commit()
    panel = await load_registration(reg_site, event, locale="en")
    assert panel.status_code == 200 and panel.json()["definition"] is not None
    no_event_id(panel, event)
    no_event_id(panel, other)
    response = await register(reg_site, token=token, locale="en")
    assert (response.status_code, response.json().get("code")) == (400, "form_expired")
    assert await regs(reg_site) == []
    assert await seat_counts(reg_site) == (0, 0)


async def test_regional_locale_casing_loads_and_submits(reg_site):
    """Events preserves BCP-47 casing (e.g. ``pt-BR``); load and submit keep it
    and snapshot the exact consent text the visitor saw."""
    event = reg_site.event
    with tenant_scope("default"):
        async with reg_site.db_state.session_factory() as db:
            await db.execute(
                update(EventText)
                .where(
                    EventText.event_id == uuid.UUID(event["event_id"]),
                    EventText.locale == "en",
                )
                .values(locale="pt-BR", title="Dia aberto", slug="dia-aberto")
            )
            await db.commit()
    from tests.support.app_harness import ADMIN, roles
    from tests.support.registration_http import TYPE, reg_config

    patched = await reg_site.put(
        f"/api/records/types/{TYPE}",
        json={
            "expected_version": 1,
            "public_submissions": reg_config(
                consent={
                    "required": True,
                    "text": {"en": "I agree (EN)", "pt-br": "Concordo (PT-BR)"},
                }
            )
        },
        headers=roles(ADMIN),
    )
    assert patched.status_code == 200, patched.text
    pt_event = {**event, "event_slug": "dia-aberto"}
    panel = await load_registration(reg_site, pt_event, locale="pt-BR")
    assert panel.status_code == 200
    body = panel.json()
    assert body["event"]["title"] == "Dia aberto"
    assert body["definition"] is not None
    assert body["definition"]["consent"]["text"] == "Concordo (PT-BR)"
    no_event_id(panel, event)
    token = body["definition"]["token"]
    response = await register(reg_site, token=token, locale="pt-BR", consent=True)
    assert response.status_code == 202
    rows = await regs(reg_site)
    assert len(rows) == 1
    assert rows[0]["data"]["sm_locale"] == "pt-BR"
    assert rows[0]["data"]["sm_consent_text"] == "Concordo (PT-BR)"
