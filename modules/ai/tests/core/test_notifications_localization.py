"""Unit tests for AI notification localization and payload boundary clamping."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sm_ai.agents.runtime import run_agent
from sm_ai.agents.types import AgentRuntimeError
from sm_ai.core import constants, services
from sm_ai.core import notifications as ai_notifications
from sm_ai.core._notification_format import (
    MAX_BODY_LEN,
    MAX_DEDUPE_LEN,
    MAX_TITLE_LEN,
    build_dedupe_key,
    build_title,
    clean_text,
)
from sm_ai.core.errors import AiError

from ._notification_helpers import all_notifications, failing_model, make_ctx, make_defn, text_model


async def test_localized_german_english_and_fallback_notifications(notif_db):
    defn = make_defn(title="Chat Assistant")

    await run_agent(
        defn,
        "de ok",
        context=make_ctx(user_id="u-de", locale="de-AT"),
        model=text_model(),
        run_id="run-de-ok",
        notify_after_seconds=0.0,
    )
    with pytest.raises(AgentRuntimeError):
        await run_agent(
            defn,
            "de fail",
            context=make_ctx(user_id="u-de", locale="de"),
            model=failing_model(AgentRuntimeError("quota_exceeded", "secret")),
            run_id="run-de-fail",
            notify_after_seconds=0.0,
        )
    await run_agent(
        make_defn(agent_id="", title=""),
        "fr fallback",
        context=make_ctx(user_id="u-en", locale="fr"),
        model=text_model(),
        run_id="run-fr-fallback",
        notify_after_seconds=0.0,
    )

    # Absent request locale falls back to live host i18n_default_locale.
    class _DeHost:
        def __init__(self) -> None:
            self.state = SimpleNamespace(
                sm=SimpleNamespace(modules=None, settings=SimpleNamespace(i18n_default_locale="de"))
            )

    de_host = _DeHost()
    ai_notifications.configure_app(de_host)
    await run_agent(
        make_defn(agent_id="", title=""),
        "host de",
        context=make_ctx(user_id="u-host-de"),
        model=text_model(),
        run_id="run-host-de",
        notify_after_seconds=0.0,
    )

    rows = await all_notifications(notif_db, "default")
    by_dedupe = {r.dedupe_key: r for r in rows}

    assert by_dedupe["ai.job_finished:completed:run-de-ok"].title == "Chat Assistant abgeschlossen"
    assert (
        by_dedupe["ai.job_finished:completed:run-de-ok"].body
        == "Ihr KI-Auftrag wurde abgeschlossen."
    )
    assert by_dedupe["ai.job_failed:failed:run-de-fail"].title == "Chat Assistant fehlgeschlagen"
    assert "Kontingent" in (by_dedupe["ai.job_failed:failed:run-de-fail"].body or "")
    assert by_dedupe["ai.job_finished:completed:run-fr-fallback"].title == "AI job finished"
    assert by_dedupe["ai.job_finished:completed:run-host-de"].title == "KI-Auftrag abgeschlossen"


def test_title_truncation_preserves_outcome_suffix_and_cleans_nul():
    long_label = "A" * 240 + "\0tail"
    for template_key, suffix in (
        ("finished_title", " finished"),
        ("approval_title", " is waiting for approval"),
        ("failed_title", " failed"),
    ):
        rendered = build_title(template_key, long_label, locale="en")
        assert len(rendered) <= MAX_TITLE_LEN
        assert rendered.endswith(suffix)
        assert "\0" not in rendered

    oversized_body = "B" * (MAX_BODY_LEN + 250) + "\0"
    clipped = clean_text(oversized_body, MAX_BODY_LEN)
    assert len(clipped) == MAX_BODY_LEN
    assert "\0" not in clipped


async def test_failure_never_leaks_exception_details_db_or_worker(notif_db, monkeypatch):
    sentinel = "SECRET-DB-DSN-998877"
    defn = make_defn()
    for run_id, exc in (
        ("run-leak-rt", AgentRuntimeError("quota_exceeded", f"detail {sentinel}")),
        ("run-leak-ai", AiError(f"raw {sentinel}")),
    ):
        with pytest.raises(AgentRuntimeError):
            await run_agent(
                defn,
                "fail",
                context=make_ctx(),
                model=failing_model(exc),
                run_id=run_id,
                notify_after_seconds=0.0,
            )

    rows = await all_notifications(notif_db, "default")
    assert len(rows) == 2
    for row in rows:
        assert sentinel not in (row.title or "")
        assert sentinel not in (row.body or "")

    sent: list[dict[str, object]] = []

    async def _fake_worker(**kwargs: object) -> list[str]:
        sent.append(kwargs)
        return ["w-1"]

    prev = services._current
    services._current = None
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _fake_worker)
    try:
        with pytest.raises(AgentRuntimeError):
            await run_agent(
                defn,
                "fail worker",
                context=make_ctx(),
                model=failing_model(AgentRuntimeError("ai_not_configured", sentinel)),
                run_id="run-leak-worker",
                notify_after_seconds=0.0,
            )
    finally:
        services._current = prev

    assert len(sent) == 1
    assert sentinel not in str(sent[0])


async def test_deduplication_and_long_run_id_digest_preservation(notif_db):
    defn = make_defn()
    prefix = "r" * 150
    run_a, run_b = f"{prefix}-alpha", f"{prefix}-beta"
    for rid in (run_a, run_a, run_b):
        await run_agent(
            defn,
            "work",
            context=make_ctx(user_id="user-dup"),
            model=text_model(),
            run_id=rid,
            notify_after_seconds=0.0,
        )
    rows = await all_notifications(notif_db, "default")
    assert len(rows) == 2
    keys = {r.dedupe_key for r in rows}
    assert len(keys) == 2
    assert all(k is not None and len(k) <= MAX_DEDUPE_LEN for k in keys)

    exact_prefix = f"{constants.NOTIFICATION_KIND_JOB_FINISHED}:completed:"
    exact = "x" * (MAX_DEDUPE_LEN - len(exact_prefix))
    assert (
        len(build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, "completed", exact))
        == MAX_DEDUPE_LEN
    )
    assert (
        build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, "completed", exact)
        == f"{exact_prefix}{exact}"
    )

    # Approval and completion keys never collide even with crafted colon-containing run IDs.
    k_approval = build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, "approval", "r", "r:tc")
    k_completed = build_dedupe_key(
        constants.NOTIFICATION_KIND_JOB_FINISHED, "completed", "approval:r:r:tc"
    )
    k_split_a = build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, "approval", "a:b", "c")
    k_split_b = build_dedupe_key(constants.NOTIFICATION_KIND_JOB_FINISHED, "approval", "a", "b:c")
    k_batch_two = build_dedupe_key(
        constants.NOTIFICATION_KIND_JOB_FINISHED, "approval", "r", "r:a", "r:b"
    )
    k_batch_one = build_dedupe_key(
        constants.NOTIFICATION_KIND_JOB_FINISHED, "approval", "r", "r:a,r:b"
    )
    assert k_approval != k_completed
    assert k_split_a != k_split_b
    assert k_batch_two != k_batch_one


async def test_worker_env_locale_precedes_db_override(monkeypatch):
    sent: list[dict[str, object]] = []

    async def _fake_worker(**kwargs: object) -> list[str]:
        sent.append(kwargs)
        return ["w-1"]

    ai_notifications.configure_app(None)
    prev = services._current
    services._current = None
    monkeypatch.setenv("SM_I18N_DEFAULT_LOCALE", "de")
    monkeypatch.setattr("sm_notifications.contracts.notify_in_worker", _fake_worker)
    try:
        await run_agent(
            make_defn(title="Worker Bot"),
            "ok",
            context=make_ctx(),
            model=text_model(),
            run_id="run-env-de-ok",
            notify_after_seconds=0.0,
        )
        with pytest.raises(AgentRuntimeError):
            await run_agent(
                make_defn(title="Worker Bot"),
                "fail",
                context=make_ctx(),
                model=failing_model(AgentRuntimeError("ai_error", "boom")),
                run_id="run-env-de-fail",
                notify_after_seconds=0.0,
            )
    finally:
        services._current = prev

    assert len(sent) == 2
    assert sent[0]["title"] == "Worker Bot abgeschlossen"
    assert sent[1]["title"] == "Worker Bot fehlgeschlagen"
