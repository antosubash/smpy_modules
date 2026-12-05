"""Kick the deliver task once the caller's transaction commits."""

from __future__ import annotations

from typing import Any, Final

from sm_notifications.core.constants import QUEUE, TASK_DELIVER

_KICKED: Final = "sm_notifications.kicked"
"""``session.info`` key: the transaction that already has a kick queued."""


def kick_after_commit(db: Any) -> None:
    """Enqueue ``notifications.deliver`` on ``db``'s commit, at most once per transaction.

    Never on a rollback (``enqueue_after_commit``'s rule). The beat sweep picks
    up anything a lost kick leaves behind, so this is only about latency.
    """
    from background_tasks import enqueue_after_commit
    from celery import signature

    sync = getattr(db, "sync_session", db)
    transaction = sync.get_nested_transaction() or sync.get_transaction()
    if transaction is not None and sync.info.get(_KICKED) is transaction:
        return
    enqueue_after_commit(db, signature(TASK_DELIVER, options={"queue": QUEUE}))
    if transaction is not None:
        sync.info[_KICKED] = transaction
