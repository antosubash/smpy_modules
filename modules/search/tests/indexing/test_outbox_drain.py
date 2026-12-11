"""Regression tests for eager outbox drain serialization and lock cleanup."""

from __future__ import annotations

import asyncio
import gc
import weakref
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sm_search.indexing.service  # noqa: F401 - initialize service before outbox_drain
from sm_search.core.settings import SearchSettings
from sm_search.indexing import outbox_drain


async def test_drain_outbox_if_eager_serializes_concurrent_drains_through_commit() -> None:
    """A second eager drain waits until the first drain's commit completes."""
    events: list[str] = []
    first_in_drain = asyncio.Event()
    release_first_commit = asyncio.Event()

    async def fake_drain(_db, _sources, *, tenant_id=None, settings=None):
        call_id = "first" if not first_in_drain.is_set() else "second"
        events.append(f"drain:{call_id}")
        if call_id == "first":
            first_in_drain.set()
        return {"paused": 0, "processed": 1, "failed": 0, "coalesced": 0}

    first_db = MagicMock()

    async def first_commit() -> None:
        events.append("commit_start:first")
        await release_first_commit.wait()
        events.append("commit_end:first")

    first_db.commit = AsyncMock(side_effect=first_commit)

    second_db = MagicMock()

    async def second_commit() -> None:
        events.append("commit:second")

    second_db.commit = AsyncMock(side_effect=second_commit)

    sources = {"articles": MagicMock()}
    cfg = SearchSettings()

    with (
        patch.object(outbox_drain, "_is_celery_eager", return_value=True),
        patch.object(outbox_drain, "drain_outbox", side_effect=fake_drain),
    ):
        task1 = asyncio.create_task(
            outbox_drain.drain_outbox_if_eager(first_db, sources, tenant_id="default", settings=cfg)
        )
        task2: asyncio.Task[None] | None = None
        try:
            await asyncio.wait_for(first_in_drain.wait(), timeout=1.0)
            task2 = asyncio.create_task(
                outbox_drain.drain_outbox_if_eager(
                    second_db, sources, tenant_id="default", settings=cfg
                )
            )
            # Let task2 reach the lock and block before releasing task1's commit.
            await asyncio.sleep(0)
            assert events == ["drain:first", "commit_start:first"]

            release_first_commit.set()
            await asyncio.wait_for(asyncio.gather(task1, task2), timeout=1.0)
        finally:
            release_first_commit.set()
            for task in (task1, task2):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (task1, task2) if t is not None), return_exceptions=True
            )

    assert events == [
        "drain:first",
        "commit_start:first",
        "commit_end:first",
        "drain:second",
        "commit:second",
    ]


def test_eager_drain_lock_does_not_retain_closed_event_loop_after_contention() -> None:
    """Contending on the per-loop lock must not prevent the loop from being GC'd."""

    async def contend() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()

        async def holder() -> None:
            async with outbox_drain._eager_drain_lock():
                entered.set()
                await release.wait()

        async def waiter() -> None:
            await entered.wait()
            async with outbox_drain._eager_drain_lock():
                pass

        t1 = asyncio.create_task(holder())
        t2 = asyncio.create_task(waiter())
        await entered.wait()
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(t1, t2)

    def run_on_short_lived_loop() -> weakref.ref[asyncio.AbstractEventLoop]:
        loop = asyncio.new_event_loop()
        ref = weakref.ref(loop)
        try:
            loop.run_until_complete(contend())
        finally:
            loop.close()
        return ref

    loop_ref = run_on_short_lived_loop()
    gc.collect()
    assert loop_ref() is None
    assert len(outbox_drain._eager_drain_locks) == 0


@pytest.mark.parametrize(
    ("indexing_paused", "has_sources", "celery_eager"),
    [
        (True, True, True),
        (False, False, True),
        (False, True, False),
    ],
    ids=["paused", "empty-sources", "not-eager"],
)
async def test_drain_outbox_if_eager_skips_when_guarded(
    indexing_paused: bool, has_sources: bool, celery_eager: bool
) -> None:
    """No lock acquisition, drain, or commit occurs when any guard short-circuits."""
    db = MagicMock()
    db.commit = AsyncMock()
    sources = {"articles": MagicMock()} if has_sources else {}
    cfg = SearchSettings(indexing_paused=indexing_paused)

    with (
        patch.object(outbox_drain, "_is_celery_eager", return_value=celery_eager),
        patch.object(outbox_drain, "_eager_drain_lock") as mock_lock,
        patch.object(outbox_drain, "drain_outbox", new_callable=AsyncMock) as mock_drain,
    ):
        await outbox_drain.drain_outbox_if_eager(db, sources, tenant_id="default", settings=cfg)
        mock_lock.assert_not_called()
        mock_drain.assert_not_awaited()
        db.commit.assert_not_awaited()


async def test_drain_outbox_if_eager_rolls_back_inside_lock_before_next_drain() -> None:
    """When commit fails, rollback finishes before a waiting drain can enter."""
    events: list[str] = []
    rollback_started = asyncio.Event()
    release_rollback = asyncio.Event()

    first_db = MagicMock()
    first_db.commit = AsyncMock(side_effect=RuntimeError("commit failed"))

    async def first_rollback() -> None:
        events.append("rollback_start:first")
        rollback_started.set()
        await release_rollback.wait()
        events.append("rollback_end:first")

    first_db.rollback = AsyncMock(side_effect=first_rollback)

    second_db = MagicMock()
    second_db.commit = AsyncMock(side_effect=lambda: events.append("commit:second"))
    second_db.rollback = AsyncMock()

    async def fake_drain(db, _sources, *, tenant_id=None, settings=None):
        events.append("drain:first" if db is first_db else "drain:second")
        return {"paused": 0, "processed": 1, "failed": 0, "coalesced": 0}

    sources = {"articles": MagicMock()}
    cfg = SearchSettings()

    with (
        patch.object(outbox_drain, "_is_celery_eager", return_value=True),
        patch.object(outbox_drain, "drain_outbox", side_effect=fake_drain),
    ):
        task1 = asyncio.create_task(
            outbox_drain.drain_outbox_if_eager(first_db, sources, tenant_id="default", settings=cfg)
        )
        task2: asyncio.Task[None] | None = None
        try:
            await asyncio.wait_for(rollback_started.wait(), timeout=1.0)
            task2 = asyncio.create_task(
                outbox_drain.drain_outbox_if_eager(
                    second_db, sources, tenant_id="default", settings=cfg
                )
            )
            await asyncio.sleep(0)
            assert events == ["drain:first", "rollback_start:first"]

            release_rollback.set()
            with pytest.raises(RuntimeError, match="commit failed"):
                await asyncio.wait_for(task1, timeout=1.0)
            await asyncio.wait_for(task2, timeout=1.0)
        finally:
            release_rollback.set()
            for task in (task1, task2):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (task1, task2) if t is not None), return_exceptions=True
            )

    assert events == [
        "drain:first",
        "rollback_start:first",
        "rollback_end:first",
        "drain:second",
        "commit:second",
    ]
