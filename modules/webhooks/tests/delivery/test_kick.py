"""Tests for ``kick_after_commit`` transaction deduplication and savepoint rollbacks."""

from __future__ import annotations

from unittest.mock import patch

from sm_webhooks.delivery.kick import kick_after_commit
from sqlalchemy import text


async def test_kick_dedupes_within_transaction_and_respects_savepoints(db):
    await db.execute(text("SELECT 1"))
    with patch("background_tasks.enqueue_after_commit") as enqueue:
        kick_after_commit(db)
        kick_after_commit(db)
        assert enqueue.call_count == 1

        # An unrelated inner savepoint rollback must preserve the outer marker.
        try:
            async with db.begin_nested():
                raise RuntimeError("inner rollback")
        except RuntimeError:
            pass
        kick_after_commit(db)
        assert enqueue.call_count == 1

        # Outer rollback clears the marker so a subsequent transaction kicks again.
        await db.rollback()
        await db.execute(text("SELECT 1"))
        kick_after_commit(db)
        assert enqueue.call_count == 2


async def test_kick_clears_marker_when_wrapping_savepoint_rolls_back(db):
    await db.execute(text("SELECT 1"))
    with patch("background_tasks.enqueue_after_commit") as enqueue:
        try:
            async with db.begin_nested():
                kick_after_commit(db)
                assert enqueue.call_count == 1
                raise RuntimeError("savepoint failed")
        except RuntimeError:
            pass

        kick_after_commit(db)
        assert enqueue.call_count == 2
