"""Runtime availability, localization, and payload boundary tests for Images notifications."""

from __future__ import annotations

import builtins
import logging
import sys
import uuid
from types import SimpleNamespace

import pytest
from sm_images.core.notifications import (
    KIND_PROCESSING_FINISHED,
    configure_app,
    notifications_available,
    register_notification_kinds,
    send_safe,
)
from sm_images.core.notifications import runtime as notif_runtime

from tests.core.conftest import all_notifs, make_collection

pytestmark = pytest.mark.notifications


async def test_german_localization_delivery(notif_pipe, monkeypatch):
    monkeypatch.setenv("SM_I18N_DEFAULT_LOCALE", "de")
    coll = await make_collection(notif_pipe, owner_id="owner-de", name="Feldstudie")
    img = await notif_pipe.image(coll)
    await notif_pipe.run(img)

    rows = await all_notifs(notif_pipe)
    assert len(rows) == 1
    assert rows[0].title == "Bildverarbeitung für Feldstudie abgeschlossen"
    assert rows[0].body == "1 Bild wurde verarbeitet."


async def test_unmounted_notifications_skips_db_work(notif_pipe):
    class _FakeApp:
        state = SimpleNamespace(sm=SimpleNamespace(modules=[]))

    app = _FakeApp()
    configure_app(app)
    try:
        assert notifications_available() is False
        coll = await make_collection(notif_pipe, owner_id="owner-off", name="Disabled")
        await notif_pipe.run(await notif_pipe.image(coll))
        assert await all_notifs(notif_pipe) == []
    finally:
        configure_app(None)


async def test_runtime_failure_and_missing_package_are_safe(notif_pipe, monkeypatch, caplog):
    coll = await make_collection(notif_pipe, owner_id="owner-safe", name="Safe")
    img = await notif_pipe.image(coll)

    with monkeypatch.context() as mp:

        async def _boom(**_kw):
            raise RuntimeError("notifications db unavailable")

        mp.setattr(notif_runtime, "_notify_in_worker", _boom)
        await notif_pipe.run(img)
    assert await all_notifs(notif_pipe) == []

    real_import = builtins.__import__

    def _missing(name, *args, **kwargs):
        if name.startswith("sm_notifications"):
            raise ImportError("no sm_notifications")
        return real_import(name, *args, **kwargs)

    caplog.clear()
    with caplog.at_level(logging.WARNING), monkeypatch.context() as mp:
        mp.setattr(builtins, "__import__", _missing)
        mp.delitem(sys.modules, "sm_notifications.contracts", raising=False)
        assert notifications_available() is False
        register_notification_kinds()
        await send_safe(
            tenant_id="default",
            recipient="owner-safe",
            kind=KIND_PROCESSING_FINISHED,
            title="t",
            body="b",
            link=f"/admin/images/{uuid.uuid4()}",
            dedupe_key="absent-check",
        )
    assert "send_failed" not in caplog.text


@pytest.mark.parametrize(
    ("title_len", "body_len", "dedupe_len"),
    [(199, 1999, 127), (200, 2000, 128), (201, 2001, 129)],
)
async def test_send_safe_clamps_limits_and_strips_nul(monkeypatch, title_len, body_len, dedupe_len):
    captured: dict[str, str] = {}

    async def _capture(**kw):
        captured["title"] = kw["title"]
        captured["body"] = kw["body"]
        captured["dedupe_key"] = kw["dedupe_key"]
        return []

    monkeypatch.setattr(notif_runtime, "_notify_in_worker", _capture)
    await send_safe(
        tenant_id="default",
        recipient="u1",
        kind=KIND_PROCESSING_FINISHED,
        title="t" * title_len + "\x00",
        body="b" * body_len + "\x00",
        link="/admin/images/1",
        dedupe_key="k" * dedupe_len + "\x00",
    )
    assert len(captured["title"]) == min(title_len, 200) and "\x00" not in captured["title"]
    assert len(captured["body"]) == min(body_len, 2000) and "\x00" not in captured["body"]
    assert (
        len(captured["dedupe_key"]) == min(dedupe_len, 128) and "\x00" not in captured["dedupe_key"]
    )
