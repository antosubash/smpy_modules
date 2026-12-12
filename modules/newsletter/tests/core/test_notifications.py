"""Tests for newsletter's optional notifications adoption (#573)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import constants
from sm_newsletter.core.notifications import (
    campaign_editor_link,
    campaign_report_link,
    notify_campaign_failed,
    notify_campaign_sent,
    register_notification_kinds,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Campaign, CampaignRender
from sm_newsletter.module import NewsletterModule
from sm_newsletter.sending import freeze_fence, rows, upkeep
from sm_notifications.contracts import all_kinds, get_kind
from sm_notifications.core import worker as notif_worker
from sm_notifications.models import Notification
from sm_notifications.module import NotificationsModule
from sqlalchemy import select
from sqlmodel import col

NOW = dt.datetime(2026, 6, 1, 12, 0, tzinfo=dt.UTC)
LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_newsletter" / "locales"


@pytest.fixture
def wire_worker(db_state, monkeypatch, captured_tasks):
    """Point ``notify_in_worker`` at the test database and suppress eager Celery kicks."""
    monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: db_state.session_factory)
    return db_state.session_factory


async def _make_campaign(
    sf: Any,
    *,
    tenant_id: str = "default",
    name: str = "Spring Update",
    status: str = "sending",
    created_by: str | None = "author-1",
    recipient_count: int = 5,
    sent_count: int = 5,
    failed_count: int = 0,
    scheduled_at: dt.datetime | None = None,
) -> int:
    with tenant_scope(tenant_id):
        async with sf() as session:
            campaign = Campaign(
                tenant_id=tenant_id,
                name=name,
                list_type_key="news",
                subject="Subject",
                status=status,
                created_by=created_by,
                recipient_count=recipient_count,
                sent_count=sent_count,
                failed_count=failed_count,
                scheduled_at=scheduled_at,
                created_at=NOW,
                updated_at=NOW,
            )
            session.add(campaign)
            await session.flush()
            cid = campaign.id
            assert cid is not None
            if status == "scheduled":
                session.add(
                    CampaignRender(
                        tenant_id=tenant_id,
                        campaign_id=cid,
                        subject="Subject",
                        preheader="",
                        html="<p>Hi</p>",
                        text="Hi",
                        content_base="https://example.org",
                        public_base="https://example.org",
                        sender="news@example.org",
                        locale="en",
                        rendered_at=NOW,
                    )
                )
            await finalize_session(session)
    return cid


async def _notifications_for(sf: Any, tenant_id: str) -> list[Notification]:
    with tenant_scope(tenant_id):
        async with sf() as session:
            stmt = (
                select(Notification)
                .where(col(Notification.tenant_id) == tenant_id)
                .order_by(col(Notification.created_at), col(Notification.id))
            )
            return list((await session.execute(stmt)).scalars().all())


def test_kinds_registered_and_locales_present() -> None:
    assert NotificationsModule().meta.name in NewsletterModule().meta.optional_depends_on
    assert register_notification_kinds() is True

    sent_kind = get_kind(constants.NOTIFICATION_KIND_CAMPAIGN_SENT)
    failed_kind = get_kind(constants.NOTIFICATION_KIND_CAMPAIGN_FAILED)
    assert sent_kind.label_key == constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_SENT
    assert failed_kind.label_key == constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_FAILED
    assert {sent_kind.key, failed_kind.key} <= {k.key for k in all_kinds()}

    for lang in ("en", "de"):
        data = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for label_key in (sent_kind.label_key, failed_kind.label_key):
            _, section, leaf = label_key.split(".")
            assert data[section][leaf].strip()


@pytest.mark.asyncio
async def test_finish_done_notifies_author_sent_and_all_failed(
    wire_worker, captured_notifications
) -> None:
    sent_id = await _make_campaign(
        wire_worker, name="May Digest", created_by="user-1", recipient_count=10, sent_count=10
    )
    failed_id = await _make_campaign(
        wire_worker,
        name="Broken Send",
        created_by="user-2",
        recipient_count=3,
        sent_count=0,
        failed_count=3,
    )

    assert await upkeep.finish_done(wire_worker, now=NOW) == 2

    notes = {n.user_id: n for n in await _notifications_for(wire_worker, "default")}
    sent_note = notes["user-1"]
    assert sent_note.kind == constants.NOTIFICATION_KIND_CAMPAIGN_SENT
    assert sent_note.title == "Campaign sent: May Digest"
    assert sent_note.body == "Sent to 10 of 10 recipients."
    assert sent_note.link == campaign_report_link(sent_id)
    assert sent_note.link.startswith("/")
    assert sent_note.dedupe_key == f"newsletter:campaign:{sent_id}:sent"
    assert len(captured_notifications.for_user("user-1")) == 1

    fail_note = notes["user-2"]
    assert fail_note.kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert fail_note.title == "Campaign failed: Broken Send"
    assert fail_note.body == "Delivery failed for all 3 recipients."
    assert fail_note.link == campaign_editor_link(failed_id)
    assert fail_note.dedupe_key == f"newsletter:campaign:{failed_id}:failed:2"


@pytest.mark.asyncio
async def test_automated_pauses_notify_author_but_manual_and_rollback_do_not(wire_worker) -> None:
    cid = await _make_campaign(wire_worker, name="Relay Trouble", created_by="user-3")
    manual_cid = await _make_campaign(wire_worker, name="Manual Pause", created_by="user-3")
    rolled_cid = await _make_campaign(wire_worker, name="Rolled Back", created_by="user-3")
    freeze_cid = await _make_campaign(
        wire_worker,
        name="Missing List",
        status="scheduled",
        created_by="user-4",
        scheduled_at=NOW - dt.timedelta(minutes=1),
    )

    with tenant_scope("default"):
        for target, code, commit in (
            (cid, constants.PAUSE_SMTP_AUTH, True),
            (manual_cid, constants.PAUSE_MANUAL, True),
            (rolled_cid, constants.PAUSE_SMTP_REJECTED, False),
        ):
            async with wire_worker() as session:
                assert await rows.pause_campaign(
                    session, tenant_id="default", campaign_id=target, code=code, now=NOW
                )
                await (finalize_session(session) if commit else session.rollback())

        async with wire_worker() as session:
            claim = await freeze_fence.claim_freeze(
                session, tenant_id="default", campaign_id=freeze_cid, now=NOW, due_by=NOW
            )
            assert claim is not None
            await freeze_fence.pause_unavailable(
                session, "default", freeze_cid, claim, NOW, constants.PAUSE_LIST_UNAVAILABLE
            )
            await finalize_session(session)

    notes = {n.user_id: n for n in await _notifications_for(wire_worker, "default")}
    assert set(notes) == {"user-3", "user-4"}
    assert notes["user-3"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert notes["user-3"].body == "Sending paused: the mail server refused the login."
    assert notes["user-3"].link == campaign_editor_link(cid)
    assert notes["user-4"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert notes["user-4"].body == "Sending paused: the newsletter list is not available."
    assert notes["user-4"].link == campaign_editor_link(freeze_cid)


@pytest.mark.unbound_tenant
@pytest.mark.asyncio
async def test_skips_missing_author_dedupes_and_isolates_tenants(wire_worker) -> None:
    no_author = await _make_campaign(wire_worker, name="Anonymous", created_by=None)
    blank_author = await _make_campaign(wire_worker, name="Blank", created_by="   ")
    assert await upkeep.finish_done(wire_worker, now=NOW) == 2
    assert await _notifications_for(wire_worker, "default") == []

    # Deduplication on identical keys; new revision produces a new failure notification.
    sent_args: dict[str, Any] = {
        "tenant_id": "tenant-a",
        "campaign_id": no_author,
        "name": "A" * 250 + "\0",
        "author_id": "alice",
        "recipient_count": 1,
        "sent_count": 1,
    }
    assert await notify_campaign_sent(**sent_args)
    assert not await notify_campaign_sent(**sent_args)

    fail_args: dict[str, Any] = {
        "tenant_id": "tenant-b",
        "campaign_id": blank_author,
        "name": "Beta",
        "author_id": "bob",
        "revision": 2,
        "reason_code": constants.PAUSE_KEILA_AUTH,
    }
    assert await notify_campaign_failed(**fail_args)
    assert not await notify_campaign_failed(**fail_args)
    assert await notify_campaign_failed(
        **{**fail_args, "revision": 4, "reason_code": constants.PAUSE_KEILA_UNAVAILABLE}
    )

    notes_a = await _notifications_for(wire_worker, "tenant-a")
    notes_b = await _notifications_for(wire_worker, "tenant-b")
    assert len(notes_a) == 1
    assert len(notes_a[0].title) <= 200
    assert "\0" not in notes_a[0].title
    assert notes_a[0].user_id == "alice"
    assert [n.dedupe_key for n in notes_b] == [
        f"newsletter:campaign:{blank_author}:failed:2",
        f"newsletter:campaign:{blank_author}:failed:4",
    ]


@pytest.mark.asyncio
async def test_graceful_noop_when_notifications_absent_or_raises(wire_worker, monkeypatch) -> None:
    cid_absent = await _make_campaign(wire_worker, name="No Notif", created_by="user-5")
    monkeypatch.setitem(sys.modules, "sm_notifications.contracts", None)
    assert register_notification_kinds() is False
    assert await upkeep.finish_done(wire_worker, now=NOW) == 1

    monkeypatch.undo()
    cid_boom = await _make_campaign(wire_worker, name="Boom Notif", created_by="user-6")

    async def _boom(**_: Any) -> list[Any]:
        raise RuntimeError("notifications database offline")

    import sm_notifications.contracts as notif_contracts

    monkeypatch.setattr(notif_contracts, "notify_in_worker", _boom)
    assert await upkeep.finish_done(wire_worker, now=NOW) == 1
    assert cid_absent != cid_boom
    assert await _notifications_for(wire_worker, "default") == []
