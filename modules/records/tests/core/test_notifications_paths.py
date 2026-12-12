"""Mutation-path coverage tests for records notifications (set_null, public submissions)."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sm_records.core.settings import RecordsSettings
from sm_records.public_submissions import system as ps_system
from sm_records.records.services.delete._lifecycle import soft_delete_record
from sm_records.records.services.records import create_record
from sqlalchemy.ext.asyncio import AsyncSession

from ._notif_helpers import mk_type, open_notif_session, upd

pytest.importorskip("sm_notifications")


@pytest.fixture(autouse=True)
def _capture_celery_kicks(captured_tasks):
    """Prevent eager Celery from executing ``notifications.deliver`` on commit."""
    yield captured_tasks


@pytest_asyncio.fixture
async def notif_db(db_state, monkeypatch: pytest.MonkeyPatch):
    async with open_notif_session(db_state, monkeypatch) as session:
        yield session


async def test_relation_set_null_notifies_assigned_referrer(
    notif_db: AsyncSession, captured_notifications
):
    settings = RecordsSettings()
    target_type = await mk_type(
        notif_db, "parent", [{"key": "name", "type": "text", "label": "Name"}]
    )
    child_type = await mk_type(
        notif_db,
        "child",
        [
            {"key": "title", "type": "text", "label": "Title"},
            {
                "key": "parent",
                "type": "relation",
                "label": "Parent",
                "options": {"target_type": "parent", "on_delete": "set_null"},
            },
        ],
        display_field="title",
    )
    parent = await create_record(
        notif_db, target_type, data={"name": "P1"}, settings=settings, actor="user-admin"
    )
    await create_record(
        notif_db,
        child_type,
        data={"title": "Child 1", "parent": {"type": "parent", "uuid": parent.uuid}},
        settings=settings,
        actor="user-owner",
    )
    await soft_delete_record(notif_db, target_type, parent, actor="user-editor", settings=settings)
    await notif_db.commit()

    notes = captured_notifications.for_user("user-owner")
    assert len(notes) == 1
    assert notes[0].title == "Child updated: Child 1"


async def test_public_submission_bookkeeping_suppresses_notifications(
    notif_db: AsyncSession, captured_notifications
):
    settings = RecordsSettings()
    rtype = await mk_type(
        notif_db,
        "contact",
        [
            {"key": "name", "type": "text", "label": "Name"},
            {"key": "assignee_id", "type": "text", "label": "Assignee"},
        ],
        public_submissions={"kind": "form"},
    )
    rec = await create_record(
        notif_db,
        rtype,
        data={"name": "Anon", "assignee_id": "user-target"},
        settings=settings,
        actor=None,
    )
    await ps_system.system_update(
        notif_db, rtype, rec, {"sm_source_page": "/contact"}, settings=settings
    )
    await notif_db.commit()
    assert captured_notifications.items == []

    # Ordinary admin edit still notifies the assignee.
    await upd(
        notif_db,
        rtype,
        rec,
        {"name": "Reviewed", "assignee_id": "user-target"},
        actor="user-editor",
    )
    await notif_db.commit()
    assert len(captured_notifications.for_user("user-target")) == 1
