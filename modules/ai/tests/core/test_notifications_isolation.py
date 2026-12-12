"""Unit tests for AI notifications isolation, link safety, timeouts, and availability guards."""

from __future__ import annotations

import asyncio
import builtins
from types import SimpleNamespace
from typing import Any

import pytest
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentRuntimeError
from sm_ai.core import _notification_format as notif_fmt
from sm_ai.core import constants, services
from sm_ai.core import notifications as ai_notifications

from ._notification_helpers import all_notifications, failing_model, make_ctx, make_defn, text_model


async def test_missing_or_blank_recipient_is_skipped(notif_db):
    defn = make_defn()
    for blank in ("", "   "):
        await run_agent(
            defn,
            "hi",
            context=make_ctx(user_id=blank),
            model=text_model(),
            notify_after_seconds=0.0,
        )
    assert await all_notifications(notif_db, "default") == []


async def test_unsafe_links_are_dropped_to_none_and_valid_boundary_kept(notif_db):
    defn = make_defn()
    bad_links = (
        "https://evil.example/steal",
        "//evil.example/x",
        "/chat/\nheader",
        "/chat\\evil",
        "/" + "a" * 2000,  # 2001 chars exceeds max 2000
        "/chat/?token=abc",
        "/chat/?TOKEN=abc",
        "/chat/?tok%65n=abc",
        "/chat/#sig=abc",
    )
    for idx, bad_link in enumerate(bad_links):
        await run_agent(
            defn,
            "hi",
            context=make_ctx(),
            model=text_model(),
            run_id=f"run-bad-link-{idx}",
            notify_after_seconds=0.0,
            notify_link=bad_link,
        )
    max_valid = "/" + "a" * 1999  # exact 2000-char boundary
    await run_agent(
        defn,
        "ok link",
        context=make_ctx(),
        model=text_model(),
        run_id="run-good-link",
        notify_after_seconds=0.0,
        notify_link=max_valid,
    )
    rows = await all_notifications(notif_db, "default")
    assert len(rows) == len(bad_links) + 1
    by_dedupe = {r.dedupe_key: r for r in rows}
    assert by_dedupe[f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:run-good-link"].link == max_valid
    for idx in range(len(bad_links)):
        assert (
            by_dedupe[f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:run-bad-link-{idx}"].link is None
        )


async def test_tenant_isolation_and_invalid_tenant_rejected(notif_db):
    defn = make_defn()
    await run_agent(
        defn,
        "org a",
        context=make_ctx(tenant_id="org-a", user_id="user-a"),
        model=text_model(),
        run_id="run-org-a",
        notify_after_seconds=0.0,
    )
    await run_agent(
        defn,
        "invalid tenant",
        context=make_ctx(tenant_id="bad tenant!", user_id="user-x"),
        model=text_model(),
        run_id="run-bad-tenant",
        notify_after_seconds=0.0,
    )
    assert len(await all_notifications(notif_db, "org-a")) == 1
    assert await all_notifications(notif_db, "org-b") == []
    assert await all_notifications(notif_db, "default") == []


async def test_unmounted_app_and_disabled_worker_skip_dispatch(notif_db, monkeypatch):
    class _FakeApp:
        def __init__(self, modules: list[Any]) -> None:
            self.state = SimpleNamespace(sm=SimpleNamespace(modules=modules))

    unmounted_app = _FakeApp([SimpleNamespace(meta=SimpleNamespace(name="Ai"))])
    ai_notifications.configure_app(unmounted_app)

    worker_calls = 0

    async def _worker(**_kwargs: Any) -> list[str]:
        nonlocal worker_calls
        worker_calls += 1
        return ["w-1"]

    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _worker)
    await run_agent(
        make_defn(),
        "unmounted",
        context=make_ctx(),
        model=text_model(),
        run_id="run-unmounted",
        notify_after_seconds=0.0,
    )
    assert await all_notifications(notif_db, "default") == []
    assert worker_calls == 0

    # Worker mode with notifications excluded from modules_enabled skips dispatch.
    ai_notifications.configure_app(None)
    monkeypatch.setattr(notif_fmt, "_worker_modules_enabled", lambda: ["ai", "chat"])
    prev = services._current
    services._current = None
    try:
        await run_agent(
            make_defn(),
            "disabled worker",
            context=make_ctx(),
            model=text_model(),
            run_id="run-worker-disabled",
            notify_after_seconds=0.0,
        )
    finally:
        services._current = prev
    assert worker_calls == 0


async def test_registration_conflict_does_not_break_ai(monkeypatch):
    def _conflict(_kind: Any) -> None:
        raise ValueError("conflicting kind metadata")

    monkeypatch.setattr("sm_notifications.contracts.register_kind", _conflict)
    assert ai_notifications.register_notification_kinds() is False

    res = await run_agent(
        make_defn(),
        "still runs",
        context=make_ctx(),
        model=text_model("ok"),
        notify_after_seconds=-1.0,
    )
    assert res.status == "completed"


async def test_dispatch_timeout_bounds_hanging_sender(monkeypatch):
    async def _hang(**_kwargs: Any) -> list[str]:
        await asyncio.Future()
        return []  # pragma: no cover

    prev = services._current
    services._current = None
    monkeypatch.setattr(ai_notifications, "_DISPATCH_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _hang)
    try:
        res = await asyncio.wait_for(
            run_agent(
                make_defn(),
                "slow notif",
                context=make_ctx(),
                model=text_model("ok"),
                run_id="run-timeout-ok",
                notify_after_seconds=0.0,
            ),
            timeout=1.0,
        )
        assert res.status == "completed"

        with pytest.raises(AgentRuntimeError):
            await asyncio.wait_for(
                run_agent(
                    make_defn(),
                    "slow fail",
                    context=make_ctx(),
                    model=failing_model(),
                    run_id="run-timeout-fail",
                    notify_after_seconds=0.0,
                ),
                timeout=1.0,
            )

        err_chunks = await asyncio.wait_for(
            _collect_stream(
                stream_agent(
                    make_defn(),
                    "stream slow fail",
                    context=make_ctx(),
                    model=failing_model(),
                    run_id="run-timeout-stream",
                    notify_after_seconds=0.0,
                )
            ),
            timeout=1.0,
        )
        assert any(c.get("type") == "RUN_ERROR" for c in err_chunks)
    finally:
        services._current = prev


async def _collect_stream(gen: Any) -> list[dict[str, Any]]:
    return [c async for c in gen]


async def test_worker_fallback_and_graceful_noop(monkeypatch):
    calls: list[dict[str, Any]] = []

    async def _fake_worker(**kwargs: Any) -> list[str]:
        calls.append(kwargs)
        return ["id-1"]

    prev = services._current
    services._current = None
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _fake_worker)
    try:
        await run_agent(
            make_defn(title="Worker Agent"),
            "work",
            context=make_ctx(tenant_id="org-w", user_id="user-w"),
            model=text_model(),
            run_id="run-worker-1",
            notify_after_seconds=0.0,
            notify_link="/chat/?thread=w1",
        )
    finally:
        services._current = prev

    assert len(calls) == 1
    assert calls[0]["tenant_id"] == "org-w"
    assert calls[0]["recipients"] == ["user-w"]
    assert calls[0]["kind"] == constants.NOTIFICATION_KIND_JOB_FINISHED
    assert calls[0]["link"] == "/chat/?thread=w1"
    assert calls[0]["dedupe_key"] == f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:run-worker-1"

    real_import = builtins.__import__

    def _block_notifications(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications" or name.startswith("sm_notifications."):
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_notifications)
    assert ai_notifications.register_notification_kinds() is False
    res = await run_agent(
        make_defn(),
        "still works",
        context=make_ctx(),
        model=text_model("ok"),
        notify_after_seconds=0.0,
    )
    assert res.status == "completed"
