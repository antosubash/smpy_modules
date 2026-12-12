"""Unit tests for AI notifications resilience: dispatch timeouts and preparation error isolation."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest
from sm_ai.agents.runtime import run_agent, stream_agent
from sm_ai.agents.types import AgentRuntimeError
from sm_ai.core import _notification_format as notif_fmt
from sm_ai.core import notifications as ai_notifications
from sm_ai.core import services

from ._notification_helpers import failing_model, make_ctx, make_defn, text_model


async def _collect_stream(gen: Any) -> list[dict[str, Any]]:
    return [c async for c in gen]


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


async def test_catalogue_error_and_stalled_locale_loader_never_break_runs(notif_db, monkeypatch):
    def _boom_catalogue(_locale: str) -> dict[str, str]:
        raise OSError("missing locale file")

    monkeypatch.setattr(notif_fmt, "_load_notifications_catalogue", _boom_catalogue)
    res = await run_agent(
        make_defn(),
        "ok",
        context=make_ctx(),
        model=text_model("preserved"),
        run_id="run-cat-ok",
        notify_after_seconds=0.0,
    )
    assert res.status == "completed"
    assert res.output == "preserved"

    with pytest.raises(AgentRuntimeError) as exc_info:
        await run_agent(
            make_defn(),
            "fail",
            context=make_ctx(),
            model=failing_model(AgentRuntimeError("quota_exceeded", "limit hit")),
            run_id="run-cat-fail",
            notify_after_seconds=0.0,
        )
    assert exc_info.value.code == "quota_exceeded"

    chunks = await _collect_stream(
        stream_agent(
            make_defn(),
            "stream ok",
            context=make_ctx(),
            model=text_model("hi"),
            run_id="run-cat-stream",
            notify_after_seconds=0.0,
        )
    )
    assert any(c.get("type") == "RUN_FINISHED" for c in chunks)

    # Stalled worker locale loader is bounded by _DISPATCH_TIMEOUT_SECONDS.
    release = threading.Event()

    def _stall_locale() -> str | None:
        release.wait(timeout=5.0)
        return "de"

    monkeypatch.setattr(notif_fmt, "_worker_default_locale", _stall_locale)
    monkeypatch.setattr(ai_notifications, "_DISPATCH_TIMEOUT_SECONDS", 0.05)
    monkeypatch.delenv("SM_I18N_DEFAULT_LOCALE", raising=False)
    try:
        res2 = await asyncio.wait_for(
            run_agent(
                make_defn(),
                "stall locale",
                context=make_ctx(),
                model=text_model("fast"),
                run_id="run-stall-locale",
                notify_after_seconds=0.0,
            ),
            timeout=1.0,
        )
        assert res2.status == "completed"
    finally:
        release.set()
