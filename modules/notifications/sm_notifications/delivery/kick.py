"""Kick the deliver task once the caller's transaction commits."""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import event
from sqlalchemy.orm import Session

from sm_notifications.core.constants import QUEUE, TASK_DELIVER

_KICKED: Final = "sm_notifications.kicked"
"""``session.info`` key: the outer transaction that already has a kick queued."""
_HOOKED: Final = "sm_notifications.kick_hooked"


def _hook_savepoint_rollback(sync: Session) -> None:
    if sync.info.get(_HOOKED):
        return
    sync.info[_HOOKED] = True

    def on_rollback(sess: Session, transaction: Any) -> None:
        # A rolled-back savepoint drops its queued kick inside ``after_commit``;
        # clear the marker so a later notify in the same outer transaction kicks.
        if getattr(transaction, "nested", False):
            sess.info.pop(_KICKED, None)

    event.listen(sync, "after_soft_rollback", on_rollback)


def kick_after_commit(db: Any) -> None:
    """Enqueue ``notifications.deliver`` on ``db``'s outer commit, at most once per transaction.

    Never on a rollback (``enqueue_after_commit``'s rule). The beat sweep picks
    up anything a lost kick leaves behind, so this is only about latency.
    """
    from background_tasks import enqueue_after_commit
    from celery import signature

    sync = getattr(db, "sync_session", db)
    transaction = sync.get_transaction()
    if transaction is not None and sync.info.get(_KICKED) is transaction:
        return
    if isinstance(sync, Session):
        _hook_savepoint_rollback(sync)
    enqueue_after_commit(db, signature(TASK_DELIVER, options={"queue": QUEUE}))
    if transaction is not None:
        sync.info[_KICKED] = transaction
