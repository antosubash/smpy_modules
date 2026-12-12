"""Worker-runtime integration tests for newsletter notifications (#573)."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from background_tasks.core import sync_db
from background_tasks.worker import principals as worker_principals
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.access.principals import PRINCIPALS_KEY, PrincipalRegistry
from simple_module_core.access.user_directory import DirectoryUser
from simple_module_db import finalize_session
from sm_newsletter.core import _notification_format as fmt
from sm_newsletter.core import _notification_runtime as notif_runtime
from sm_newsletter.core import constants
from sm_newsletter.core import worker as newsletter_worker
from sm_newsletter.core.notifications import (
    configure_app,
    notify_campaign_failed,
    notify_campaign_sent,
)
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.models import Base as NewsletterBase
from sm_newsletter.sending import rows, upkeep
from sm_notifications.core import worker as notif_worker
from sm_notifications.models import Base as NotificationsBase

from tests.core._notif_helpers import (
    NOW,
    make_campaign,
    notifications_for,
    wire_worker,  # noqa: F401 - pytest fixture
)


@pytest.mark.asyncio
async def test_worker_session_factory_binds_principal_registry_and_delivers(
    tmp_path, monkeypatch, captured_tasks
) -> None:
    """Real ``worker_session_factory()`` + real ``principal_for()`` without mocking it."""
    configure_app(None)
    db_file = tmp_path / "worker_notif.db"
    sync_url = f"sqlite:///{db_file}"
    monkeypatch.setattr(sync_db, "async_database_url", lambda: f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setattr(
        sync_db, "engine_tenancy", lambda: sync_db.EngineTenancy(tenant_strict=False)
    )
    monkeypatch.setattr(sync_db, "database_options", dict)

    perms = PermissionRegistry()
    perms.map_role("editor", [constants.PERM_VIEW])

    class _Dir:
        async def get_many(
            self, _db: Any, ids: list[str], *, with_roles: bool = False
        ) -> dict[str, DirectoryUser]:
            return {
                uid: DirectoryUser(
                    id=uid,
                    email=f"{uid}@example.org",
                    full_name=uid,
                    is_active=True,
                    roles=("editor",) if with_roles else (),
                )
                for uid in ids
                if uid == "real-author"
            }

    registry = PrincipalRegistry(
        permissions=perms,
        directory=_Dir(),
        multi_tenant=False,
        default_tenant="default",
    )
    monkeypatch.setattr(worker_principals, "worker_principal_registry", lambda: registry)
    monkeypatch.setattr(worker_principals, "principal_revision", lambda: 99)

    async def _allow_list(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(notif_runtime, "can_read_campaign_list", _allow_list)
    newsletter_worker.reset_worker_runtime()
    try:
        sf = newsletter_worker.worker_session_factory()
        assert sf.kw["info"][PRINCIPALS_KEY] is registry
        monkeypatch.setattr(notif_worker, "worker_session_factory", lambda: sf)

        async with sf() as session:
            conn = await session.connection()
            await conn.run_sync(NewsletterBase.metadata.create_all)
            await conn.run_sync(NotificationsBase.metadata.create_all)
            await finalize_session(session)

        sent_cid = await make_campaign(sf, name="Worker Real", created_by="real-author")
        pause_cid = await make_campaign(sf, name="Worker Pause", created_by="real-author")
        denied_cid = await make_campaign(sf, name="Unknown Author", created_by="missing-user")

        with tenant_scope("default"):
            async with sf() as session:
                assert await rows.pause_campaign(
                    session,
                    tenant_id="default",
                    campaign_id=pause_cid,
                    code=constants.PAUSE_SMTP_AUTH,
                    now=NOW,
                )
                await finalize_session(session)

        assert await upkeep.finish_done(sf, now=NOW) == 2
        notes = await notifications_for(sf, "default")
        assert {n.dedupe_key for n in notes} == {
            f"newsletter:campaign:{sent_cid}:sent",
            f"newsletter:campaign:{pause_cid}:failed:2",
        }
        assert denied_cid != sent_cid
        assert sync_url
    finally:
        newsletter_worker.reset_worker_runtime()


@pytest.mark.asyncio
async def test_worker_resolves_db_configured_default_locale(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    """Without a live app or env var, worker notifications honor DB-configured host locale."""
    configure_app(None)
    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    monkeypatch.setattr(notif_runtime, "_worker_db_default_locale", lambda: "de")

    sent_cid = await make_campaign(
        wire_worker, name="Herbst", created_by="de-author", recipient_count=2, sent_count=2
    )
    pause_cid = await make_campaign(wire_worker, name="Fehler", created_by="de-author")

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
    notes = await notifications_for(wire_worker, "default")
    by_key = {n.dedupe_key: n for n in notes}
    assert by_key[f"newsletter:campaign:{sent_cid}:sent"].title == "Kampagne gesendet: Herbst"
    assert (
        by_key[f"newsletter:campaign:{sent_cid}:sent"].body == "An 2 von 2 Empfängern gesendet."
    )
    assert (
        by_key[f"newsletter:campaign:{pause_cid}:failed:2"].body
        == "Versand pausiert: Der Mailserver hat die Anmeldung verweigert."
    )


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
    assert await notify_campaign_failed(
        tenant_id="default",
        campaign_id=cid,
        name="Monatsbrief",
        author_id="de-user",
        revision=4,
        recipient_count=5,
        failed_count=1,
        bounced_count=1,
        list_type_key="news",
        locale="de",
    )

    notes = await notifications_for(wire_worker, "default")
    assert len(notes) == 4
    assert notes[0].title == "Kampagne gesendet: Monatsbrief"
    assert notes[0].body == "An 1 von 1 Empfänger gesendet."
    assert notes[1].title == "Kampagne fehlgeschlagen: Monatsbrief"
    assert notes[1].body == "Versand pausiert: Der Mailserver hat die Anmeldung verweigert."
    assert (
        notes[2].body
        == "Keine Zustellungen bestätigt (4 fehlgeschlagen oder unbestätigt). Prüfen Sie den"
        " Kampagnenbericht vor einem erneuten Versand."
    )
    assert (
        notes[3].body
        == "Keine Zustellungen bestätigt (2 von 5 fehlgeschlagen oder unbestätigt). Prüfen Sie den"
        " Kampagnenbericht vor einem erneuten Versand."
    )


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
    assert fmt.build_title("sent_title", "campaign_sent", "   \0  ", locale="en") == (
        "Campaign sent"
    )
    assert fmt.build_title("failed_title", "campaign_failed", "\0", locale="de") == (
        "Kampagne fehlgeschlagen"
    )
    assert len(fmt.clip("B" * 2000, 2000)) == 2000
    clipped = fmt.clip("B" * 2001, 2000)
    assert len(clipped) == 2000
    assert clipped.endswith("…")


@pytest.mark.asyncio
async def test_locale_failure_never_breaks_finish_done_and_skips_when_disabled(
    wire_worker, monkeypatch  # noqa: F811
) -> None:
    """Formatting/locale failures are isolated; disabled/anonymous runs skip DB locale reads."""
    locale_tids: list[int] = []
    main_tid = threading.get_ident()

    def _boom_locale() -> str | None:
        locale_tids.append(threading.get_ident())
        raise RuntimeError("locale lookup failed")

    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    monkeypatch.setattr(notif_runtime, "_worker_db_default_locale", _boom_locale)

    # Missing author and disabled notifications must not invoke DB locale lookup at all.
    await make_campaign(wire_worker, name="Anon", created_by=None)
    assert await upkeep.finish_done(wire_worker, now=NOW) == 1
    assert locale_tids == []

    with monkeypatch.context() as mp:
        mp.setenv("SM_MODULES_ENABLED", '["Settings", "Records", "Newsletter"]')
        await make_campaign(wire_worker, name="Disabled", created_by="u-disabled")
        assert await upkeep.finish_done(wire_worker, now=NOW) == 1
        assert locale_tids == []

    # DB locale lookup runs off the event-loop thread and failures never abort finish_done.
    await make_campaign(wire_worker, name="First", created_by="u-1")
    await make_campaign(wire_worker, name="Second", created_by="u-2")
    assert await upkeep.finish_done(wire_worker, now=NOW) == 2
    assert len(locale_tids) == 2
    assert all(tid != main_tid for tid in locale_tids)

    # Formatting failures after locale resolution also never abort finish_done.
    with monkeypatch.context() as mp:
        mp.setattr(notif_runtime, "_worker_db_default_locale", lambda: "en")
        mp.setattr(fmt, "build_title", lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("bad")))
        await make_campaign(wire_worker, name="Fmt1", created_by="u-3")
        await make_campaign(wire_worker, name="Fmt2", created_by="u-4")
        assert await upkeep.finish_done(wire_worker, now=NOW) == 2
    assert await notifications_for(wire_worker, "default") == []
