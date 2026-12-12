"""Security, resilience, unmounted-host, and boundary tests for newsletter notifications (#573)."""

from __future__ import annotations

import datetime as dt
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from simple_module_db import finalize_session
from sm_newsletter.campaigns.access import can_read_campaign_list
from sm_newsletter.core import _notification_runtime as notif_runtime
from sm_newsletter.core import constants
from sm_newsletter.core.notifications import (
    configure_app,
    notifications_available,
    register_notification_kinds,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign
from sm_newsletter.sending import freeze_fence, rows, upkeep
from sqlalchemy import select, text
from sqlmodel import col

from tests.core._notif_helpers import (
    NOW,
    make_campaign,
    make_principal,
    notifications_for,
    wire_worker,  # noqa: F401 - pytest fixture
)


@pytest.mark.asyncio
async def test_access_checks_block_revoked_view_narrowed_list_and_non_members(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    c_no_perm = await make_campaign(wire_worker, name="No Perm", created_by="revoked-perm")
    c_no_list = await make_campaign(wire_worker, name="No List", created_by="narrowed-list")
    c_no_member = await make_campaign(wire_worker, name="No Member", created_by="removed-member")
    c_pause_denied = await make_campaign(
        wire_worker, name="Pause Denied", created_by="revoked-perm"
    )

    async def _principal_with_role(_session: Any, user_id: str, _tenant_id: str) -> Any:
        if user_id == "removed-member":
            return None
        if user_id == "revoked-perm":
            return make_principal(user_id, permissions=frozenset())
        if user_id == "narrowed-list":
            return make_principal(user_id, roles=("narrowed",))
        return make_principal(user_id)

    async def _list_check(_session: Any, *, tenant_id: str, type_key: str, roles: Any) -> bool:
        return "narrowed" not in list(roles)

    monkeypatch.setattr(notif_runtime, "principal_for", _principal_with_role)
    monkeypatch.setattr(notif_runtime, "can_read_campaign_list", _list_check)

    with tenant_scope("default"):
        async with wire_worker() as session:
            assert await rows.pause_campaign(
                session,
                tenant_id="default",
                campaign_id=c_pause_denied,
                code=constants.PAUSE_SMTP_AUTH,
                now=NOW,
            )
            await finalize_session(session)

    assert await upkeep.finish_done(wire_worker, now=NOW) == 3
    assert {c_no_perm, c_no_list, c_no_member}
    assert await notifications_for(wire_worker, "default") == []


@pytest.mark.asyncio
async def test_pause_revoked_before_commit_suppresses_notification(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    cid = await make_campaign(wire_worker, name="Revoked Mid-Tx", created_by="u-revoke")
    allowed = True

    async def _principal(_session: Any, user_id: str, _tenant_id: str) -> Any:
        return make_principal(user_id) if allowed else None

    monkeypatch.setattr(notif_runtime, "principal_for", _principal)

    with tenant_scope("default"):
        async with wire_worker() as session:
            assert await rows.pause_campaign(
                session, tenant_id="default", campaign_id=cid, code=constants.PAUSE_SMTP_AUTH,
                now=NOW,
            )
            # Revoke access before commit; post-commit delivery must re-verify and suppress.
            allowed = False
            await finalize_session(session)

    assert await notifications_for(wire_worker, "default") == []


@pytest.mark.asyncio
async def test_pause_prep_sql_error_rolls_back_savepoint_not_pause(wire_worker) -> None:  # noqa: F811
    send_cid = await make_campaign(wire_worker, name="Send Pause", created_by="u-1")
    freeze_cid = await make_campaign(
        wire_worker,
        name="Freeze Pause",
        status="scheduled",
        created_by="u-2",
        scheduled_at=NOW - dt.timedelta(minutes=1),
    )

    with tenant_scope("default"):
        async with wire_worker() as session:
            real_execute = session.execute
            calls = 0

            async def _fail_on_prep(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == 2:
                    return await real_execute(text("SELECT * FROM _nonexistent_notif_prep_table"))
                return await real_execute(stmt, *args, **kwargs)

            session.execute = _fail_on_prep  # type: ignore[method-assign]
            assert await rows.pause_campaign(
                session,
                tenant_id="default",
                campaign_id=send_cid,
                code=constants.PAUSE_SMTP_REJECTED,
                now=NOW,
            )
            session.execute = real_execute  # type: ignore[method-assign]
            await finalize_session(session)

        async with wire_worker() as session:
            claim = await freeze_fence.claim_freeze(
                session, tenant_id="default", campaign_id=freeze_cid, now=NOW, due_by=NOW
            )
            assert claim is not None
            real_execute = session.execute
            calls = 0

            async def _fail_freeze_prep(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == 2:
                    return await real_execute(text("SELECT * FROM _nonexistent_notif_prep_table"))
                return await real_execute(stmt, *args, **kwargs)

            session.execute = _fail_freeze_prep  # type: ignore[method-assign]
            await freeze_fence.pause_unavailable(
                session, "default", freeze_cid, claim, NOW, constants.PAUSE_HTTPS_REQUIRED
            )
            session.execute = real_execute  # type: ignore[method-assign]
            await finalize_session(session)

        async with wire_worker() as session:
            found = (
                await session.execute(
                    select(Campaign).where(col(Campaign.id).in_([send_cid, freeze_cid]))
                )
            ).scalars().all()
            assert {c.id: (c.status, c.revision) for c in found} == {
                send_cid: ("paused", 2),
                freeze_cid: ("paused", 2),
            }

    assert await notifications_for(wire_worker, "default") == []


@pytest.mark.asyncio
async def test_missing_list_pause_fails_closed_with_real_list_access(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    monkeypatch.setattr(notif_runtime, "can_read_campaign_list", can_read_campaign_list)
    freeze_cid = await make_campaign(
        wire_worker,
        name="Deleted List",
        status="scheduled",
        created_by="u-deleted-list",
        scheduled_at=NOW - dt.timedelta(minutes=1),
    )
    with tenant_scope("default"):
        async with wire_worker() as session:
            claim = await freeze_fence.claim_freeze(
                session, tenant_id="default", campaign_id=freeze_cid, now=NOW, due_by=NOW
            )
            assert claim is not None
            await freeze_fence.pause_unavailable(
                session, "default", freeze_cid, claim, NOW, constants.PAUSE_LIST_UNAVAILABLE
            )
            await finalize_session(session)

    assert await notifications_for(wire_worker, "default") == []


@pytest.mark.asyncio
async def test_unmounted_notifications_module_emits_no_rows(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    class _FakeApp:
        def __init__(self) -> None:
            other = SimpleNamespace(meta=SimpleNamespace(name="Settings"))
            self.state = SimpleNamespace(sm=SimpleNamespace(modules=[other]))

    fake_app = _FakeApp()
    configure_app(fake_app)
    assert notifications_available() is False

    sent_cid = await make_campaign(wire_worker, name="Unmounted Sent", created_by="u-1")
    pause_cid = await make_campaign(wire_worker, name="Unmounted Pause", created_by="u-2")

    with tenant_scope("default"):
        async with wire_worker() as session:
            assert await rows.pause_campaign(
                session,
                tenant_id="default",
                campaign_id=pause_cid,
                code=constants.PAUSE_SMTP_AUTH,
                now=NOW,
            )
            await finalize_session(session)

    assert await upkeep.finish_done(wire_worker, now=NOW) == 1
    assert sent_cid != pause_cid
    assert await notifications_for(wire_worker, "default") == []

    # App-free worker mode with Notifications excluded from SM_MODULES_ENABLED.
    configure_app(None)
    monkeypatch.setenv("SM_MODULES_ENABLED", '["Settings", "Records", "Newsletter"]')
    assert notifications_available() is False
    worker_cid = await make_campaign(wire_worker, name="Worker Disabled", created_by="u-3")
    assert await upkeep.finish_done(wire_worker, now=NOW) == 1
    assert worker_cid != sent_cid
    assert await notifications_for(wire_worker, "default") == []


@pytest.mark.asyncio
async def test_conflicting_registration_absent_package_and_raising_notifier(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    import sm_notifications.contracts as notif_contracts

    with monkeypatch.context() as mp:
        def _conflict(_kind: Any) -> None:
            raise ValueError("kind already registered with different metadata")

        mp.setattr(notif_contracts, "register_kind", _conflict)
        assert register_notification_kinds() is False

    c_absent = await make_campaign(wire_worker, name="No Notif", created_by="user-5")
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "sm_notifications.contracts", None)
        assert register_notification_kinds() is False
        assert notifications_available() is False
        assert await upkeep.finish_done(wire_worker, now=NOW) == 1

    c_boom = await make_campaign(wire_worker, name="Boom Notif", created_by="user-6")
    with monkeypatch.context() as mp:
        async def _boom(**_: Any) -> list[Any]:
            raise RuntimeError("notifications database offline")

        mp.setattr(notif_contracts, "notify_in_worker", _boom)
        assert await upkeep.finish_done(wire_worker, now=NOW) == 1

    assert c_absent != c_boom
    assert await notifications_for(wire_worker, "default") == []
