"""Security, resilience, unmounted-host, and boundary tests for newsletter notifications (#573)."""

from __future__ import annotations

import datetime as dt
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import _notification_format as fmt
from sm_newsletter.core import _notification_runtime as notif_runtime
from sm_newsletter.core import constants
from sm_newsletter.core import notifications as notif_mod
from sm_newsletter.core.notifications import (
    configure_app,
    notifications_available,
    register_notification_kinds,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign
from sm_newsletter.sending import freeze_fence, rows, upkeep
from sqlalchemy import select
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

    async def _principal(_session: Any, user_id: str, _tenant_id: str) -> Any:
        if user_id == "removed-member":
            return None
        if user_id == "revoked-perm":
            return make_principal(user_id, permissions=frozenset())
        return make_principal(user_id)

    async def _list_check(_session: Any, *, tenant_id: str, type_key: str, roles: Any) -> bool:
        return "narrowed" not in list(roles)

    async def _principal_with_role(_session: Any, user_id: str, tenant_id: str) -> Any:
        if user_id == "narrowed-list":
            return make_principal(user_id, roles=("narrowed",))
        return await _principal(_session, user_id, tenant_id)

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
async def test_pause_prep_db_error_does_not_roll_back_pause(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    send_cid = await make_campaign(wire_worker, name="Send Pause", created_by="u-1")
    freeze_cid = await make_campaign(
        wire_worker,
        name="Freeze Pause",
        status="scheduled",
        created_by="u-2",
        scheduled_at=NOW - dt.timedelta(minutes=1),
    )

    async def _explode(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError("transient db error during notification prep")

    monkeypatch.setattr(notif_mod, "author_can_view_campaign", _explode)

    with tenant_scope("default"):
        async with wire_worker() as session:
            assert await rows.pause_campaign(
                session,
                tenant_id="default",
                campaign_id=send_cid,
                code=constants.PAUSE_SMTP_REJECTED,
                now=NOW,
            )
            await finalize_session(session)

        async with wire_worker() as session:
            claim = await freeze_fence.claim_freeze(
                session, tenant_id="default", campaign_id=freeze_cid, now=NOW, due_by=NOW
            )
            assert claim is not None
            await freeze_fence.pause_unavailable(
                session, "default", freeze_cid, claim, NOW, constants.PAUSE_LIST_UNAVAILABLE
            )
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
async def test_unmounted_notifications_module_emits_no_rows(wire_worker) -> None:  # noqa: F811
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


@pytest.mark.parametrize(
    ("name", "expected_len", "ends_ellipsis"),
    [
        ("A" * (199 - len("Campaign sent: ")), 199, False),
        ("A" * (200 - len("Campaign sent: ")), 200, False),
        ("A" * (201 - len("Campaign sent: ")), 200, True),
    ],
)
def test_title_length_boundaries(name: str, expected_len: int, ends_ellipsis: bool) -> None:
    title = fmt.build_title("sent_title", "campaign_sent", name, locale="en")
    assert len(title) == expected_len
    assert title.endswith("…") is ends_ellipsis


def test_title_sanitization_and_body_clip_boundaries() -> None:
    assert fmt.build_title("sent_title", "campaign_sent", "Hi\0There", locale="en") == (
        "Campaign sent: HiThere"
    )
    assert fmt.build_title("sent_title", "campaign_sent", "   \0  ", locale="en") == "Campaign sent"
    assert fmt.build_title("failed_title", "campaign_failed", "\0", locale="de") == (
        "Kampagne fehlgeschlagen"
    )
    assert len(fmt.clip("B" * 2000, 2000)) == 2000
    clipped = fmt.clip("B" * 2001, 2000)
    assert len(clipped) == 2000
    assert clipped.endswith("…")
