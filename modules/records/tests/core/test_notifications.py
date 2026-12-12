"""Unit tests for records' optional notifications adoption (#573)."""

from __future__ import annotations

import builtins
import importlib.resources
import json
from typing import Any

import pytest
import pytest_asyncio
from sm_records.core import constants, notifications
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import tenant_scope
from sm_records.models import RecordStatus
from sm_records.module import RecordsModule
from sm_records.records.services.records import create_record, update_record
from sm_records.records.services.types import create_type
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

sm_notifications = pytest.importorskip("sm_notifications")
from sm_notifications.contracts import get_kind  # noqa: E402
from sm_notifications.models import Base as NotificationsBase  # noqa: E402
from sm_notifications.models import Notification  # noqa: E402
from sm_notifications.module import NotificationsModule  # noqa: E402


@pytest.fixture(autouse=True)
def _capture_celery_kicks(captured_tasks):
    """Prevent eager Celery from executing ``notifications.deliver`` on commit."""
    yield captured_tasks


@pytest_asyncio.fixture
async def notif_db(db_state) -> AsyncSession:
    """Session on a DB that has both records and notifications tables."""
    async with db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
    async with db_state.session_factory() as session:
        yield session


async def _mk_type(
    db: AsyncSession, key: str, fields: list[dict[str, Any]], *, display_field: str | None = None
):
    return await create_type(
        db,
        key=key,
        label=key.title(),
        display_field=display_field,
        settings=RecordsSettings(),
        fields_raw=fields,
    )


async def _upd(
    db: AsyncSession, rtype, rec, data: dict[str, Any], *, actor: str | None, status=None
):
    return await update_record(
        db,
        rtype,
        rec,
        expected_version=rec.version,
        data=data,
        status=status,
        settings=RecordsSettings(),
        actor=actor,
    )


def _locale_value(lang: str, dotted_key: str) -> Any:
    raw = (importlib.resources.files("sm_records") / "locales" / f"{lang}.json").read_text("utf-8")
    data: Any = json.loads(raw)
    namespace, *parts = dotted_key.split(".")
    assert namespace == constants.PERM_GROUP
    for part in parts:
        data = data[part]
    return data


def test_kind_registered_at_import_with_real_locales_and_optional_dep():
    assert NotificationsModule().meta.name in RecordsModule().meta.optional_depends_on
    kind = get_kind(constants.NOTIFICATION_KIND_ASSIGNED_CHANGED)
    assert kind.key == "records.assigned_changed"
    assert kind.label_key == "records.notifications.assigned_changed"
    assert kind.label == "Assigned record updated"
    assert _locale_value("en", kind.label_key)
    assert _locale_value("de", kind.label_key)


async def test_update_notifies_creator_when_edited_by_another_actor(
    notif_db: AsyncSession, captured_notifications
):
    rtype = await _mk_type(
        notif_db,
        "task",
        [{"key": "title", "type": "text", "label": "Title"}],
        display_field="title",
    )
    rec = await create_record(
        notif_db, rtype, data={"title": "Release"}, settings=RecordsSettings(), actor="user-owner"
    )
    updated = await _upd(
        notif_db,
        rtype,
        rec,
        {"title": "Release v2"},
        actor="user-editor",
        status=RecordStatus.PUBLISHED,
    )
    await notif_db.commit()

    notes = captured_notifications.for_user("user-owner")
    assert len(notes) == 1
    note = notes[0]
    assert note.kind == constants.NOTIFICATION_KIND_ASSIGNED_CHANGED
    assert note.link == f"/admin/records/task/{updated.uuid}"
    assert not note.link.startswith("http")
    assert "Task updated: Release v2" in note.title
    assert "draft to published" in (note.body or "")

    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].user_id == "user-owner"
    assert rows[0].dedupe_key == f"records:changed:{rtype.id}:{updated.uuid}:v{updated.version}"


async def test_update_notifies_explicit_assignee_fields_and_skips_invalid_values(
    notif_db: AsyncSession, captured_notifications
):
    rtype = await _mk_type(
        notif_db,
        "ticket",
        [
            {"key": "title", "type": "text", "label": "Title"},
            {"key": "assignee_id", "type": "text", "label": "Assignee"},
            {"key": "assigned_to", "type": "json", "label": "Assigned to"},
        ],
        display_field="title",
    )
    payload = {
        "title": "Fix login",
        "assignee_id": "user-assignee",
        "assigned_to": ["user-watcher", "Jane Doe", "", 123, "user-assignee"],
    }
    rec = await create_record(
        notif_db, rtype, data=payload, settings=RecordsSettings(), actor="user-creator"
    )
    await _upd(notif_db, rtype, rec, {**payload, "title": "Fix login now"}, actor="user-creator")
    await notif_db.commit()

    assert len(captured_notifications.for_user("user-assignee")) == 1
    assert len(captured_notifications.for_user("user-watcher")) == 1
    assert captured_notifications.for_user("user-creator") == []
    assert captured_notifications.for_user("Jane Doe") == []


async def test_self_update_and_unassigned_record_are_skipped(
    notif_db: AsyncSession, captured_notifications
):
    settings = RecordsSettings()
    user_upper = "550E8400-E29B-41D4-A716-446655440000"
    user_lower = user_upper.lower()
    rtype = await _mk_type(
        notif_db, "case", [{"key": "assignee_id", "type": "text", "label": "Assignee"}]
    )
    self_rec = await create_record(
        notif_db, rtype, data={"assignee_id": user_upper}, settings=settings, actor=user_lower
    )
    await _upd(notif_db, rtype, self_rec, {"assignee_id": user_upper}, actor=user_lower)
    unassigned = await create_record(notif_db, rtype, data={}, settings=settings, actor=None)
    await _upd(notif_db, rtype, unassigned, {}, actor="user-editor")
    await notif_db.commit()
    assert captured_notifications.items == []


async def test_deduplication_per_record_version(notif_db: AsyncSession):
    rtype = await _mk_type(notif_db, "item", [{"key": "name", "type": "text", "label": "Name"}])
    rec = await create_record(
        notif_db, rtype, data={"name": "One"}, settings=RecordsSettings(), actor="user-owner"
    )
    v2 = await _upd(notif_db, rtype, rec, {"name": "Two"}, actor="user-editor")
    assert (
        await notifications.notify_assigned_record_changed(
            notif_db, rtype, v2, actor="user-editor"
        )
        == []
    )
    await _upd(notif_db, rtype, v2, {"name": "Three"}, actor="user-editor")
    await notif_db.commit()

    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert {row.dedupe_key for row in rows} == {
        f"records:changed:{rtype.id}:{v2.uuid}:v2",
        f"records:changed:{rtype.id}:{v2.uuid}:v3",
    }


@pytest.mark.unbound_tenant
async def test_tenant_isolation(db_state):
    async with db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
    with tenant_scope("alpha"):
        async with db_state.session_factory() as db:
            rtype = await _mk_type(
                db, "issue", [{"key": "title", "type": "text", "label": "Title"}]
            )
            rec = await create_record(
                db, rtype, data={"title": "Alpha"}, settings=RecordsSettings(), actor="user-owner"
            )
            await _upd(db, rtype, rec, {"title": "Alpha updated"}, actor="user-editor")
            await db.commit()

    with tenant_scope("alpha"):
        async with db_state.session_factory() as db:
            alpha_rows = (await db.execute(select(Notification))).scalars().all()
            assert len(alpha_rows) == 1
            assert alpha_rows[0].tenant_id == "alpha"
    with tenant_scope("beta"):
        async with db_state.session_factory() as db:
            assert (await db.execute(select(Notification))).scalars().all() == []


async def test_graceful_noop_when_notifications_absent_or_fails(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    rtype = await _mk_type(db, "doc", [{"key": "title", "type": "text", "label": "Title"}])
    rec = await create_record(
        db, rtype, data={"title": "v1"}, settings=RecordsSettings(), actor="owner"
    )

    # 1. Missing notifications tables on plain ``db``: savepoint protects update.
    v2 = await _upd(db, rtype, rec, {"title": "v2"}, actor="editor")
    assert v2.version == 2

    # 2. ``notify`` raising unexpectedly: savepoint protects update.
    async def _boom(*args: Any, **kwargs: Any) -> list[Any]:
        raise RuntimeError("notification backend down")

    monkeypatch.setattr("sm_notifications.contracts.notify", _boom)
    v3 = await _upd(db, rtype, v2, {"title": "v3"}, actor="editor")
    assert v3.version == 3

    # 3. ``sm_notifications`` absent (ImportError): graceful no-op.
    real_import = builtins.__import__

    def _block(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block)
    assert notifications.register_notification_kinds() is False
    v4 = await _upd(db, rtype, v3, {"title": "v4"}, actor="editor")
    assert v4.version == 4
    await db.commit()
