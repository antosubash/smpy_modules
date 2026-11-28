"""The organiser's list uses current event titles without rewriting the stored snapshot."""

from __future__ import annotations

import uuid

import pytest
from sm_events.core import locales
from sm_events.core.tenancy import tenant_scope
from sm_events.models import EventText
from sqlalchemy import update

from tests.support.app_harness import ADMIN, roles
from tests.support.registration_http import TYPE, register, regs


@pytest.fixture
def bilingual_events():
    previous = locales.supported()
    locales.use("en", "de")
    yield
    locales.use(*previous)


async def test_admin_list_title_is_fresh(reg_site):
    await register(reg_site)
    with tenant_scope("default"):
        async with reg_site.db_state.session_factory() as db:
            await db.execute(
                update(EventText)
                .where(EventText.event_id == uuid.UUID(reg_site.event["event_id"]))
                .values(title="New title")
            )
            await db.commit()
    row = (await regs(reg_site))[0]
    assert row["data"]["sm_event_title"] == "New title"
    page = await reg_site.get(
        f"/admin/records/{TYPE}",
        headers=roles(ADMIN)
        | {
            "X-Inertia": "true",
            "X-Inertia-Version": "1.0",
        },
    )
    assert page.status_code == 200
    assert page.json()["props"]["records"]["items"][0]["data"]["sm_event_title"] == "New title"
    # A list projection does not edit the record or its versioned snapshot.
    detail = await reg_site.get(
        f"/api/records/types/{TYPE}/records/{row['uuid']}", headers=roles(ADMIN)
    )
    assert detail.json()["data"]["sm_event_title"] == "Open day"


async def test_admin_list_preserves_each_signups_title_language(reg_site, bilingual_events):
    assert (await register(reg_site, "english@example.org", locale="en")).status_code == 202
    assert (await register(reg_site, "german@example.org", locale="de")).status_code == 202
    with tenant_scope("default"):
        async with reg_site.db_state.session_factory() as db:
            for locale, title in (("en", "New English title"), ("de", "Neuer deutscher Titel")):
                await db.execute(
                    update(EventText)
                    .where(
                        EventText.event_id == uuid.UUID(reg_site.event["event_id"]),
                        EventText.locale == locale,
                    )
                    .values(title=title)
                )
            await db.commit()
    rows = await regs(reg_site)
    assert {row["data"]["sm_locale"]: row["data"]["sm_event_title"] for row in rows} == {
        "en": "New English title",
        "de": "Neuer deutscher Titel",
    }
