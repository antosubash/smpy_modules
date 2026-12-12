"""Tests for newsletter's optional notifications adoption (#573)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest
from simple_module_db import finalize_session
from sm_newsletter.core import constants
from sm_newsletter.core.notifications import (
    notify_campaign_failed,
    notify_campaign_sent,
    register_notification_kinds,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.module import NewsletterModule
from sm_newsletter.sending import freeze_fence, rows, upkeep
from sm_notifications.contracts import all_kinds, get_kind
from sm_notifications.module import NotificationsModule

from tests.core._notif_helpers import (
    NOW,
    make_campaign,
    notifications_for,
    wire_worker,  # noqa: F401 - pytest fixture
)

LOCALES_DIR = Path(__file__).resolve().parents[2] / "sm_newsletter" / "locales"


def test_kinds_registered_at_import_and_locales_present() -> None:
    assert NotificationsModule().meta.name in NewsletterModule().meta.optional_depends_on
    # Import-time registration must already have populated the registry.
    sent_kind = get_kind(constants.NOTIFICATION_KIND_CAMPAIGN_SENT)
    failed_kind = get_kind(constants.NOTIFICATION_KIND_CAMPAIGN_FAILED)
    assert sent_kind.label_key == constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_SENT
    assert failed_kind.label_key == constants.NOTIFICATION_LABEL_KEY_CAMPAIGN_FAILED
    assert {sent_kind.key, failed_kind.key} <= {k.key for k in all_kinds()}
    assert register_notification_kinds() is True

    for lang in ("en", "de"):
        data = json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for label_key in (sent_kind.label_key, failed_kind.label_key):
            _, section, leaf = label_key.split(".")
            assert data[section][leaf].strip()


@pytest.mark.asyncio
async def test_finish_done_outcomes_sent_bounced_mixed_partial_and_skipped(
    wire_worker, captured_notifications  # noqa: F811
) -> None:
    sent_id = await make_campaign(
        wire_worker, name="May Digest", created_by="u-sent", recipient_count=10, sent_count=10
    )
    failed_id = await make_campaign(
        wire_worker,
        name="Broken Send",
        created_by="u-fail",
        recipient_count=3,
        sent_count=0,
        failed_count=3,
    )
    bounced_id = await make_campaign(
        wire_worker,
        name="All Bounced",
        created_by="u-bounce",
        recipient_count=5,
        sent_count=0,
        bounced_count=5,
    )
    mixed_id = await make_campaign(
        wire_worker,
        name="Mixed Failure",
        created_by="u-mixed",
        recipient_count=5,
        sent_count=0,
        failed_count=2,
        bounced_count=3,
    )
    partial_id = await make_campaign(
        wire_worker,
        name="Partial Success",
        created_by="u-partial",
        recipient_count=6,
        sent_count=4,
        failed_count=1,
        bounced_count=1,
    )
    skipped_id = await make_campaign(
        wire_worker,
        name="All Skipped",
        created_by="u-skip",
        recipient_count=4,
        sent_count=0,
        failed_count=0,
        bounced_count=0,
    )

    assert await upkeep.finish_done(wire_worker, now=NOW) == 6
    all_notes = await notifications_for(wire_worker, "default")
    assert len(all_notes) == 6
    notes = {n.user_id: n for n in all_notes}

    assert notes["u-sent"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_SENT
    assert notes["u-sent"].title == "Campaign sent: May Digest"
    assert notes["u-sent"].body == "Sent to 10 of 10 recipients."
    assert notes["u-sent"].link == f"/admin/newsletter/campaigns/{sent_id}/report"
    assert notes["u-sent"].dedupe_key == f"newsletter:campaign:{sent_id}:sent"
    assert len(captured_notifications.for_user("u-sent")) == 1

    assert notes["u-fail"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert notes["u-fail"].body == "Delivery failed for all 3 recipients."
    assert notes["u-fail"].link == f"/admin/newsletter/campaigns/{failed_id}"
    assert notes["u-fail"].dedupe_key == f"newsletter:campaign:{failed_id}:failed:2"

    assert notes["u-bounce"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert notes["u-bounce"].body == "Delivery failed for all 5 recipients."
    assert notes["u-bounce"].link == f"/admin/newsletter/campaigns/{bounced_id}"

    assert notes["u-mixed"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert notes["u-mixed"].body == "Delivery failed for all 5 recipients."
    assert notes["u-mixed"].link == f"/admin/newsletter/campaigns/{mixed_id}"

    assert notes["u-partial"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_SENT
    assert notes["u-partial"].body == "Sent to 4 of 6 recipients (2 failed)."
    assert notes["u-partial"].link == f"/admin/newsletter/campaigns/{partial_id}/report"

    assert notes["u-skip"].kind == constants.NOTIFICATION_KIND_CAMPAIGN_SENT
    assert notes["u-skip"].body == "No messages were sent (4 recipients skipped or suppressed)."
    assert notes["u-skip"].link == f"/admin/newsletter/campaigns/{skipped_id}/report"


@pytest.mark.asyncio
async def test_automated_pauses_notify_author_but_manual_and_rollback_do_not(
    wire_worker,  # noqa: F811
) -> None:
    cid = await make_campaign(wire_worker, name="Relay Trouble", created_by="user-3")
    manual_cid = await make_campaign(wire_worker, name="Manual Pause", created_by="user-3")
    rolled_cid = await make_campaign(wire_worker, name="Rolled Back", created_by="user-3")
    freeze_cid = await make_campaign(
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

    all_notes = await notifications_for(wire_worker, "default")
    assert len(all_notes) == 2
    by_key = {n.dedupe_key: n for n in all_notes}
    assert set(by_key) == {
        f"newsletter:campaign:{cid}:failed:2",
        f"newsletter:campaign:{freeze_cid}:failed:2",
    }
    relay_note = by_key[f"newsletter:campaign:{cid}:failed:2"]
    assert relay_note.user_id == "user-3"
    assert relay_note.kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert relay_note.body == "Sending paused: The mail server refused the login."
    assert relay_note.link == f"/admin/newsletter/campaigns/{cid}"

    freeze_note = by_key[f"newsletter:campaign:{freeze_cid}:failed:2"]
    assert freeze_note.user_id == "user-4"
    assert freeze_note.kind == constants.NOTIFICATION_KIND_CAMPAIGN_FAILED
    assert freeze_note.body == "Sending paused: The newsletter list is not available."
    assert freeze_note.link == f"/admin/newsletter/campaigns/{freeze_cid}"


@pytest.mark.asyncio
async def test_german_locale_notification_messages(wire_worker) -> None:  # noqa: F811
    cid = await make_campaign(wire_worker, name="Monatsbrief", created_by="de-user")
    assert await notify_campaign_sent(
        tenant_id="default",
        campaign_id=cid,
        name="Monatsbrief",
        author_id="de-user",
        recipient_count=1,
        sent_count=1,
        list_type_key="news",
        locale="de",
    )
    assert await notify_campaign_failed(
        tenant_id="default",
        campaign_id=cid,
        name="Monatsbrief",
        author_id="de-user",
        revision=2,
        reason_code=constants.PAUSE_SMTP_AUTH,
        list_type_key="news",
        locale="de",
    )
    assert await notify_campaign_failed(
        tenant_id="default",
        campaign_id=cid,
        name="Monatsbrief",
        author_id="de-user",
        revision=3,
        failed_count=4,
        list_type_key="news",
        locale="de",
    )

    notes = await notifications_for(wire_worker, "default")
    assert len(notes) == 3
    assert notes[0].title == "Kampagne gesendet: Monatsbrief"
    assert notes[0].body == "An 1 von 1 Empfänger gesendet."
    assert notes[1].title == "Kampagne fehlgeschlagen: Monatsbrief"
    assert notes[1].body == "Versand pausiert: Der Mailserver hat die Anmeldung verweigert."
    assert notes[2].body == "Zustellung für alle 4 Empfänger fehlgeschlagen."


@pytest.mark.unbound_tenant
@pytest.mark.asyncio
async def test_skips_missing_author_dedupes_and_isolates_tenants(
    wire_worker,  # noqa: F811
) -> None:
    no_author = await make_campaign(wire_worker, name="Anonymous", created_by=None)
    blank_author = await make_campaign(wire_worker, name="Blank", created_by="   ")
    assert await upkeep.finish_done(wire_worker, now=NOW) == 2
    assert await notifications_for(wire_worker, "default") == []

    sent_args: dict[str, Any] = {
        "tenant_id": "tenant-a",
        "campaign_id": no_author,
        "name": "Alpha",
        "author_id": "alice",
        "recipient_count": 1,
        "sent_count": 1,
        "list_type_key": "news",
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
        "list_type_key": "news",
    }
    assert await notify_campaign_failed(**fail_args)
    assert not await notify_campaign_failed(**fail_args)
    assert await notify_campaign_failed(
        **{**fail_args, "revision": 4, "reason_code": constants.PAUSE_KEILA_UNAVAILABLE}
    )

    notes_a = await notifications_for(wire_worker, "tenant-a")
    notes_b = await notifications_for(wire_worker, "tenant-b")
    assert len(notes_a) == 1
    assert notes_a[0].user_id == "alice"
    assert [n.dedupe_key for n in notes_b] == [
        f"newsletter:campaign:{blank_author}:failed:2",
        f"newsletter:campaign:{blank_author}:failed:4",
    ]
