"""Security, access-control, batching, limit, and resilience tests for records notifications."""

from __future__ import annotations

import builtins
import logging
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from simple_module_core.access.principals import PRINCIPALS_KEY, PrincipalRegistry
from simple_module_core.access.resources import ResourcePrincipal
from simple_module_core.access.user_directory import DirectoryUser
from sm_records.core import notifications
from sm_records.core.settings import RecordsSettings
from sm_records.core.tenancy import tenant_scope
from sm_records.records.services.records import create_record
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.pg_support import make_sqlite_db_state

from ._notif_helpers import (
    allow_all_viewers,
    make_principal,
    mk_type,
    open_notif_session,
    upd,
)

sm_notifications = pytest.importorskip("sm_notifications")
from sm_notifications.models import Notification  # noqa: E402


@pytest.fixture(autouse=True)
def _capture_celery_kicks(captured_tasks):
    """Prevent eager Celery from executing ``notifications.deliver`` on commit."""
    yield captured_tasks


@pytest_asyncio.fixture
async def notif_db(db_state, monkeypatch: pytest.MonkeyPatch):
    async with open_notif_session(db_state, monkeypatch) as session:
        yield session


async def test_access_control_enforces_view_perm_allowed_roles_and_tenant_membership(
    notif_db: AsyncSession, monkeypatch: pytest.MonkeyPatch, captured_notifications
):
    allow_all_viewers(
        monkeypatch,
        overrides={
            "user-allowed": make_principal("user-allowed", roles=("staff",)),
            "user-no-perm": ResourcePrincipal(user_id="user-no-perm", roles=("staff",)),
            "user-wrong-role": make_principal("user-wrong-role", roles=("guest",)),
            "user-admin-excluded": make_principal(
                "user-admin-excluded", roles=("admin",), permissions=frozenset({"*"})
            ),
            "user-revoked": None,
        },
    )
    rtype = await mk_type(
        notif_db,
        "secret",
        [
            {"key": "title", "type": "text", "label": "Title"},
            {"key": "assigned_to", "type": "json", "label": "Assigned"},
        ],
        allowed_roles=["staff"],
        display_field="title",
    )
    rec = await create_record(
        notif_db,
        rtype,
        data={
            "title": "Classified",
            "assigned_to": [
                "user-allowed",
                "user-no-perm",
                "user-wrong-role",
                "user-admin-excluded",
                "user-revoked",
            ],
        },
        settings=RecordsSettings(),
        actor="user-revoked",
    )
    await upd(notif_db, rtype, rec, rec.data, actor="user-editor")
    await notif_db.commit()

    assert [n.user_id for n in captured_notifications.items] == ["user-allowed"]

    # Multi-tenant mode: non-members are excluded even with a valid principal.
    async def _no_member(_db: Any, _uid: str, _tenant: str) -> str | None:
        return None

    async def _active(_db: Any, _tenant: str) -> bool:
        return True

    notif_db.info[PRINCIPALS_KEY] = SimpleNamespace(
        multi_tenant=True, membership_role=_no_member, tenant_active=_active
    )
    v3 = await upd(notif_db, rtype, rec, rec.data, actor="user-editor")
    assert v3.version == 3
    await notif_db.commit()
    assert len(captured_notifications.items) == 1


@pytest.mark.unbound_tenant
async def test_real_principal_registry_with_custom_membership_provider():
    """Real multi-tenant PrincipalRegistry without tenants tables (custom provider)."""
    from sm_notifications.models import Base as NotificationsBase

    class _CustomDir:
        async def get_many(
            self, _db: Any, ids: list[str], *, with_roles: bool = False
        ) -> dict[str, DirectoryUser]:
            users = {
                "member-1": DirectoryUser("member-1", "m@example.invalid", roles=("staff",)),
                "outsider-1": DirectoryUser("outsider-1", "o@example.invalid", roles=("staff",)),
                "inactive-1": DirectoryUser(
                    "inactive-1", "i@example.invalid", roles=("staff",), is_active=False
                ),
            }
            return {k: v for k, v in users.items() if k in ids}

    async def _custom_membership(_db: Any, uid: str, tenant_id: str) -> str | None:
        return "member" if (uid == "member-1" and tenant_id == "acme") else None

    async def _custom_active(_db: Any, tenant_id: str) -> bool:
        return tenant_id == "acme"

    reg = PrincipalRegistry(
        multi_tenant=True,
        directory=_CustomDir(),
        membership_role=_custom_membership,
        tenant_active=_custom_active,
    )
    reg.permissions.map_role("staff", ["records.view"])

    state = await make_sqlite_db_state()
    try:
        async with state.engine.begin() as conn:
            await conn.run_sync(NotificationsBase.metadata.create_all)
        notifications.configure_app(None)
        with tenant_scope("acme"):
            async with state.session_factory() as db:
                db.info[PRINCIPALS_KEY] = reg
                rtype = await mk_type(
                    db, "proj", [{"key": "assigned_to", "type": "json", "label": "Assigned"}]
                )
                payload = {"assigned_to": ["member-1", "outsider-1", "inactive-1"]}
                rec = await create_record(
                    db, rtype, data=payload, settings=RecordsSettings(), actor="creator"
                )
                await upd(db, rtype, rec, payload, actor="editor")
                await db.commit()
                rows = (await db.execute(select(Notification))).scalars().all()
                assert [(r.user_id, r.tenant_id) for r in rows] == [("member-1", "acme")]
    finally:
        await state.engine.dispose()


@pytest.mark.parametrize("count", [500, 501, 1001])
async def test_recipient_batching_over_500_and_rollback(notif_db: AsyncSession, count: int):
    rtype = await mk_type(
        notif_db,
        f"mass{count}",
        [{"key": "assigned_to", "type": "json", "label": "Assigned"}],
    )
    users = [f"u-{i}" for i in range(count)]
    # Include duplicates and the actor to verify dedupe + exclusion across batch boundaries.
    payload = {"assigned_to": [*users, users[0], "user-editor"]}
    rec = await create_record(
        notif_db, rtype, data=payload, settings=RecordsSettings(), actor="user-creator"
    )
    await upd(notif_db, rtype, rec, payload, actor="user-editor")
    await notif_db.commit()

    rows = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows) == count

    # Rollback of outer transaction must leave zero new notifications.
    await upd(notif_db, rtype, rec, payload, actor="user-editor")
    await notif_db.rollback()
    rows_after = (await notif_db.execute(select(Notification))).scalars().all()
    assert len(rows_after) == count


async def test_unmounted_notifications_module_is_noop_and_mounted_delivers(
    notif_db: AsyncSession, captured_notifications
):
    rtype = await mk_type(notif_db, "note", [{"key": "title", "type": "text", "label": "Title"}])
    rec = await create_record(
        notif_db, rtype, data={"title": "v1"}, settings=RecordsSettings(), actor="user-owner"
    )

    class _FakeApp:
        def __init__(self, module_names: list[str]) -> None:
            mods = [SimpleNamespace(meta=SimpleNamespace(name=n)) for n in module_names]
            self.state = SimpleNamespace(sm=SimpleNamespace(modules=mods))

    unmounted_app = _FakeApp(["Records"])
    notifications.configure_app(unmounted_app)
    v2 = await upd(notif_db, rtype, rec, {"title": "v2"}, actor="user-editor")
    await notif_db.commit()
    assert captured_notifications.items == []

    mounted_app = _FakeApp(["Records", "Notifications"])
    notifications.configure_app(mounted_app)
    await upd(notif_db, rtype, v2, {"title": "v3"}, actor="user-editor")
    await notif_db.commit()
    assert len(captured_notifications.for_user("user-owner")) == 1


async def test_missing_notifications_tables_isolated_in_savepoint_and_no_pii_in_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    allow_all_viewers(monkeypatch)
    notifications.configure_app(None)
    state = await make_sqlite_db_state()
    try:
        async with state.session_factory() as db:
            db.info[PRINCIPALS_KEY] = SimpleNamespace(multi_tenant=False)
            rtype = await mk_type(
                db,
                "doc",
                [{"key": "title", "type": "text", "label": "Title"}],
                display_field="title",
            )
            secret_title = "TOP_SECRET_TITLE_XYZ"
            secret_user = "SECRET_RECIPIENT_999"
            rec = await create_record(
                db,
                rtype,
                data={"title": secret_title},
                settings=RecordsSettings(),
                actor=secret_user,
            )
            with caplog.at_level(logging.WARNING, logger="sm_records.core.notifications"):
                v2 = await upd(db, rtype, rec, {"title": secret_title}, actor="editor")
            await db.commit()
            assert v2.version == 2
            assert any("failed to notify" in r.message for r in caplog.records)
            for rec_log in caplog.records:
                assert secret_title not in rec_log.getMessage()
                assert secret_user not in rec_log.getMessage()
    finally:
        await state.engine.dispose()


async def test_notify_runtime_error_sanitizes_logs_and_import_error_is_noop(
    notif_db: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    rtype = await mk_type(
        notif_db, "doc", [{"key": "title", "type": "text", "label": "Title"}], display_field="title"
    )
    rec = await create_record(
        notif_db,
        rtype,
        data={"title": "SENSITIVE_TITLE"},
        settings=RecordsSettings(),
        actor="SENSITIVE_USER",
    )

    async def _boom(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise RuntimeError("SQL params: SENSITIVE_TITLE SENSITIVE_USER")

    monkeypatch.setattr("sm_notifications.contracts.notify", _boom)
    with caplog.at_level(logging.WARNING, logger="sm_records.core.notifications"):
        v2 = await upd(notif_db, rtype, rec, {"title": "SENSITIVE_TITLE"}, actor="editor")
    assert v2.version == 2
    assert any("RuntimeError" in r.message for r in caplog.records)
    for rec_log in caplog.records:
        assert "SENSITIVE_TITLE" not in rec_log.getMessage()
        assert "SENSITIVE_USER" not in rec_log.getMessage()

    real_import = builtins.__import__

    def _block(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block)
    assert notifications.register_notification_kinds() is False
    v3 = await upd(notif_db, rtype, v2, {"title": "v3"}, actor="editor")
    assert v3.version == 3
    await notif_db.commit()
