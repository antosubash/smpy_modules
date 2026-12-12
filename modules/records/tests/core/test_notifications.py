"""Unit tests for records' optional notifications adoption (#573)."""

from __future__ import annotations

import importlib.resources
import json
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.access.principals import PRINCIPALS_KEY
from sm_records.core import constants, notifications
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import tenant_scope
from sm_records.models import RecordStatus
from sm_records.module import RecordsModule
from sm_records.records.services.delete._lifecycle import soft_delete_record
from sm_records.records.services.delete._purge import hard_delete_record
from sm_records.records.services.records import create_record
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ._notif_helpers import allow_all_viewers, mk_type, open_notif_session, upd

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
async def notif_db(db_state, monkeypatch: pytest.MonkeyPatch):
    async with open_notif_session(db_state, monkeypatch) as session:
        yield session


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


async def test_update_notifies_creator_and_localizes_messages(
    notif_db: AsyncSession, captured_notifications
):
    rtype = await mk_type(
        notif_db,
        "task",
        [{"key": "title", "type": "text", "label": "Title"}],
        display_field="title",
    )
    rec = await create_record(
        notif_db, rtype, data={"title": "Release"}, settings=RecordsSettings(), actor="user-owner"
    )
    updated = await upd(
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
    assert note.title == "Task updated: Release v2"
    assert note.body == "Status changed from Draft to Published (version 2)."

    # German locale rendering (status change + plain save)
    v3 = await upd(
        notif_db,
        rtype,
        updated,
        {"title": "Release v3"},
        actor="user-editor",
        status=RecordStatus.DRAFT,
        notify=False,
    )
    await notifications.notify_assigned_record_changed(
        notif_db, rtype, v3, actor="user-editor", status_before="published", locale="de-AT"
    )
    await notif_db.commit()
    de_note = captured_notifications.for_user("user-owner")[-1]
    assert de_note.title == "Task aktualisiert: Release v3"
    assert de_note.body == "Status von Veröffentlicht auf Entwurf geändert (Version 3)."


async def test_explicit_assignee_fields_override_creator_and_skip_actor(
    notif_db: AsyncSession, captured_notifications
):
    rtype = await mk_type(
        notif_db,
        "ticket",
        [
            {"key": "title", "type": "text", "label": "Title"},
            {"key": "assignee_id", "type": "text", "label": "Assignee"},
            {"key": "assigned_to", "type": "json", "label": "Assigned to"},
            {"key": "owner_id", "type": "text", "label": "Owner"},
        ],
        display_field="title",
    )
    user_a = "550e8400-e29b-41d4-a716-446655440000"
    rec = await create_record(
        notif_db,
        rtype,
        data={
            "title": "Outage",
            "assignee_id": user_a.upper(),
            "assigned_to": [user_a, "user-b", "   ", 123, "bad id"],
            "owner_id": "user-actor",
        },
        settings=RecordsSettings(),
        actor="user-creator",
    )
    await upd(
        notif_db,
        rtype,
        rec,
        {
            "title": "Outage (mitigated)",
            "assignee_id": user_a.upper(),
            "assigned_to": [user_a, "user-b", "   ", 123, "bad id"],
            "owner_id": "user-actor",
        },
        actor="user-actor",
    )
    await notif_db.commit()

    assert len(captured_notifications.for_user(user_a)) == 1
    assert len(captured_notifications.for_user("user-b")) == 1
    assert captured_notifications.for_user("user-actor") == []
    assert captured_notifications.for_user("user-creator") == []


async def test_self_update_and_unassigned_records_emit_nothing(
    notif_db: AsyncSession, captured_notifications
):
    settings = RecordsSettings()
    user_upper = "550E8400-E29B-41D4-A716-446655440000"
    user_lower = user_upper.lower()
    rtype = await mk_type(
        notif_db, "case", [{"key": "assignee_id", "type": "text", "label": "Assignee"}]
    )
    self_rec = await create_record(
        notif_db, rtype, data={"assignee_id": user_upper}, settings=settings, actor=user_lower
    )
    await upd(notif_db, rtype, self_rec, {"assignee_id": user_upper}, actor=user_lower)
    unassigned = await create_record(notif_db, rtype, data={}, settings=settings, actor=None)
    await upd(notif_db, rtype, unassigned, {}, actor="user-editor")
    await notif_db.commit()
    assert captured_notifications.items == []


async def test_deduplication_and_reimport_after_purge(notif_db: AsyncSession):
    rtype = await mk_type(notif_db, "item", [{"key": "name", "type": "text", "label": "Name"}])
    rec = await create_record(
        notif_db, rtype, data={"name": "One"}, settings=RecordsSettings(), actor="user-owner"
    )
    original_uuid = rec.uuid
    v2 = await upd(notif_db, rtype, rec, {"name": "Two"}, actor="user-editor")
    assert (
        await notifications.notify_assigned_record_changed(notif_db, rtype, v2, actor="user-editor")
        == []
    )
    await notif_db.commit()

    # Purge and re-create with the same UUID (simulating import of a purged UUID)
    await soft_delete_record(notif_db, rtype, v2, actor="user-editor", settings=RecordsSettings())
    await hard_delete_record(notif_db, rtype, v2)
    await notif_db.commit()

    reimported = await create_record(
        notif_db,
        rtype,
        data={"name": "Reimported"},
        settings=RecordsSettings(),
        actor="user-owner",
    )
    reimported.uuid = original_uuid
    await notif_db.flush()
    re_v2 = await upd(notif_db, rtype, reimported, {"name": "Reimported v2"}, actor="user-editor")
    assert (
        await notifications.notify_assigned_record_changed(
            notif_db, rtype, re_v2, actor="user-editor"
        )
        == []
    )
    await notif_db.commit()

    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == 2
    assert rows[0].dedupe_key != rows[1].dedupe_key


@pytest.mark.unbound_tenant
async def test_tenant_isolation_and_cross_tenant_mismatch(
    db_state, monkeypatch: pytest.MonkeyPatch
):
    allow_all_viewers(monkeypatch)

    async def _member_role(_db: AsyncSession, _uid: str, tenant_id: str) -> str | None:
        return "member" if tenant_id in {"alpha", "beta"} else None

    async def _tenant_active(_db: AsyncSession, _tenant_id: str) -> bool:
        return True

    async with db_state.engine.begin() as conn:
        await conn.run_sync(NotificationsBase.metadata.create_all)
    with tenant_scope("alpha"):
        async with db_state.session_factory() as db:
            db.info[PRINCIPALS_KEY] = SimpleNamespace(
                multi_tenant=True, membership_role=_member_role, tenant_active=_tenant_active
            )
            rtype = await mk_type(db, "issue", [{"key": "title", "type": "text", "label": "Title"}])
            rec = await create_record(
                db, rtype, data={"title": "Alpha"}, settings=RecordsSettings(), actor="user-owner"
            )
            v2 = await upd(db, rtype, rec, {"title": "Alpha updated"}, actor="user-editor")
            await db.commit()

    # Invoking notify for an alpha record under beta scope must fail closed.
    with tenant_scope("beta"):
        async with db_state.session_factory() as db:
            db.info[PRINCIPALS_KEY] = SimpleNamespace(
                multi_tenant=True, membership_role=_member_role, tenant_active=_tenant_active
            )
            assert (
                await notifications.notify_assigned_record_changed(
                    db, rtype, v2, actor="user-editor"
                )
                == []
            )
            await db.commit()

    with tenant_scope("alpha"):
        async with db_state.session_factory() as db:
            alpha_rows = (await db.execute(select(Notification))).scalars().all()
            assert len(alpha_rows) == 1
            assert alpha_rows[0].tenant_id == "alpha"
    with tenant_scope("beta"):
        async with db_state.session_factory() as db:
            assert (await db.execute(select(Notification))).scalars().all() == []


@pytest.mark.parametrize(
    ("raw_user", "expected"),
    [
        ("a" * 255, ["a" * 255]),
        ("a" * 256, []),
        ("user\0bad", []),
        ("user with space", []),
    ],
)
def test_user_id_boundary_limits(raw_user: str, expected: list[str]):
    rec = SimpleNamespace(data={"assignee_id": raw_user}, created_by=None)
    assert notifications.assigned_recipients(rec) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("length", "limit", "truncated"),
    [(200, 200, False), (201, 200, True), (2000, 2000, False), (2001, 2000, True)],
)
def test_clean_text_boundary_limits_and_nul_stripping(length: int, limit: int, truncated: bool):
    cleaned = notifications._clean_text("x" * length, limit)
    assert len(cleaned) == limit
    assert cleaned.endswith("…") is truncated
    assert "\0" not in notifications._clean_text("hello\0world", 200)
