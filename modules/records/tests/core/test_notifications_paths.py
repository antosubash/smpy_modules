"""Mutation-path coverage tests for records notifications (set_null, public submissions)."""

from __future__ import annotations

import subprocess
import sys
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.access.principals import PRINCIPALS_KEY
from sm_records.core import _notification_runtime as notif_runtime
from sm_records.core import notifications
from sm_records.core.settings import RecordsSettings
from sm_records.public_submissions import system as ps_system
from sm_records.records.services.delete._lifecycle import soft_delete_record
from sm_records.records.services.records import create_record
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import make_sqlite_db_state

from ._notif_helpers import allow_all_viewers, mk_type, open_notif_session, upd

sm_notifications = pytest.importorskip("sm_notifications")
from sm_notifications.models import Base as NotificationsBase  # noqa: E402
from sm_notifications.models import Notification  # noqa: E402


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
        display_field="name",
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

    # Ordinary admin edit notifies the assignee but keeps submitted PII out of the title.
    updated = await upd(
        notif_db,
        rtype,
        rec,
        {"name": "alice@example.com", "assignee_id": "user-target"},
        actor="user-editor",
    )
    await notif_db.commit()
    notes = captured_notifications.for_user("user-target")
    assert len(notes) == 1
    assert "alice@example.com" not in notes[0].title
    assert updated.uuid in notes[0].title


@pytest.mark.parametrize(
    "module_name",
    [
        "sm_records.seed",
        "sm_records.records.services.records",
        "sm_records.records.services.delete._delete_plan",
        "sm_records.core.live",
    ],
)
def test_standalone_module_imports_have_no_cycle(module_name: str):
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


async def test_directory_bulk_prefilter_bounds_queries_and_works_without_users_table(
    monkeypatch: pytest.MonkeyPatch,
):
    state = await make_sqlite_db_state()
    try:
        async with state.engine.begin() as conn:
            await conn.run_sync(NotificationsBase.metadata.create_all)
        valid_uid = str(uuid.uuid4())
        inactive_uid = str(uuid.uuid4())
        directory_calls = 0
        principal_calls = 0

        class _ExternalDirectory:
            async def get_many(
                self, _db: Any, ids: list[str], *, with_roles: bool = False
            ) -> dict[str, Any]:
                nonlocal directory_calls
                directory_calls += 1
                out: dict[str, Any] = {}
                if valid_uid in ids:
                    out[valid_uid] = SimpleNamespace(is_active=True)
                if inactive_uid in ids:
                    out[inactive_uid] = SimpleNamespace(is_active=False)
                return out

        async def _counting_principal(_db: Any, uid: str, _tenant: str) -> Any:
            nonlocal principal_calls
            principal_calls += 1
            return SimpleNamespace(
                user_id=uid,
                roles=("editor",),
                permissions=frozenset({"records.view"}),
                has=lambda p: p == "records.view",
            )

        monkeypatch.setattr(notif_runtime, "principal_for", _counting_principal)
        notifications.configure_app(None)
        async with state.session_factory() as db:
            db.info[PRINCIPALS_KEY] = SimpleNamespace(
                multi_tenant=False, directory=_ExternalDirectory()
            )
            rtype = await mk_type(
                db, "ext", [{"key": "assigned_to", "type": "json", "label": "Assigned"}]
            )
            ghosts = [str(uuid.uuid4()) for _ in range(1200)]
            payload = {"assigned_to": [*ghosts, inactive_uid, valid_uid]}
            rec = await create_record(
                db, rtype, data=payload, settings=RecordsSettings(), actor="creator"
            )
            await upd(db, rtype, rec, payload, actor="editor")
            await db.commit()
            rows = (await db.execute(select(Notification))).scalars().all()
            assert [r.user_id for r in rows] == [valid_uid]
            assert directory_calls == 3  # 1202 IDs in chunks of 500
            assert principal_calls == 1  # only the 1 active user reached principal_for
    finally:
        await state.engine.dispose()


async def test_concurrent_apps_isolate_mount_state_and_locale(monkeypatch: pytest.MonkeyPatch):
    allow_all_viewers(monkeypatch)
    state_a = await make_sqlite_db_state()
    state_b = await make_sqlite_db_state()
    state_c = await make_sqlite_db_state()
    try:
        for st in (state_a, state_b, state_c):
            async with st.engine.begin() as conn:
                await conn.run_sync(NotificationsBase.metadata.create_all)

        class _App:
            def __init__(self, st: Any, modules: list[str], locale: str) -> None:
                mods = [SimpleNamespace(meta=SimpleNamespace(name=n)) for n in modules]
                self.state = SimpleNamespace(
                    sm=SimpleNamespace(
                        db=st,
                        modules=mods,
                        settings=SimpleNamespace(i18n_default_locale=locale),
                    )
                )

        app_de = _App(state_a, ["Records", "Notifications"], "de")
        app_off = _App(state_b, ["Records"], "en")
        notifications.configure_app(app_de)
        notifications.configure_app(app_off)

        async with (
            state_a.session_factory() as db_a,
            state_b.session_factory() as db_b,
            state_c.session_factory() as db_c,
        ):
            for s in (db_a, db_b, db_c):
                s.info[PRINCIPALS_KEY] = SimpleNamespace(multi_tenant=False)
            ta = await mk_type(
                db_a, "doc", [{"key": "t", "type": "text", "label": "T"}], display_field="t"
            )
            tb = await mk_type(
                db_b, "doc", [{"key": "t", "type": "text", "label": "T"}], display_field="t"
            )
            tc = await mk_type(
                db_c, "doc", [{"key": "t", "type": "text", "label": "T"}], display_field="t"
            )
            ra = await create_record(
                db_a, ta, data={"t": "Hallo"}, settings=RecordsSettings(), actor="u1"
            )
            rb = await create_record(
                db_b, tb, data={"t": "Hello"}, settings=RecordsSettings(), actor="u1"
            )
            rc = await create_record(
                db_c, tc, data={"t": "Worker"}, settings=RecordsSettings(), actor="u1"
            )
            await upd(db_a, ta, ra, {"t": "Hallo 2"}, actor="u2")
            await upd(db_b, tb, rb, {"t": "Hello 2"}, actor="u2")
            await upd(db_c, tc, rc, {"t": "Worker 2"}, actor="u2")
            await db_a.commit()
            await db_b.commit()
            await db_c.commit()
            rows_a = (await db_a.execute(select(Notification))).scalars().all()
            rows_b = (await db_b.execute(select(Notification))).scalars().all()
            rows_c = (await db_c.execute(select(Notification))).scalars().all()
            assert len(rows_a) == 1
            assert "aktualisiert" in rows_a[0].title
            assert rows_b == []
            # Unregistered engine C must NOT inherit app_off's disabled state or app_de's locale.
            assert len(rows_c) == 1
            assert "updated" in rows_c[0].title
    finally:
        notifications.configure_app(None)
        await state_a.engine.dispose()
        await state_b.engine.dispose()
        await state_c.engine.dispose()


async def test_missing_principal_registry_short_circuits_cleanly():
    state = await make_sqlite_db_state()
    try:
        async with state.session_factory() as db:
            rtype = await mk_type(db, "cli", [{"key": "t", "type": "text", "label": "T"}])
            rec = await create_record(
                db, rtype, data={"t": "1"}, settings=RecordsSettings(), actor="u1"
            )
            assert (
                await notifications.notify_assigned_record_changed(db, rtype, rec, actor="u2") == []
            )
    finally:
        await state.engine.dispose()
