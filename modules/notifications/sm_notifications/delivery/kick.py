"""Kick the deliver task once the caller's transaction commits."""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import event
from sqlalchemy.orm import Session

from sm_notifications.core.constants import QUEUE, TASK_DELIVER

_KICKED: Final = "sm_notifications.kicked"
"""``session.info`` key: the outer transaction that already has a kick queued."""
_HOOKED: Final = "sm_notifications.kick_hooked"


def _open_savepoints(sync: Session) -> set[Any]:
    """Every nested savepoint enclosing the session's current point."""
    savepoints: set[Any] = set()
    tx = sync.get_nested_transaction()
    while tx is not None:
        if getattr(tx, "nested", False):
            savepoints.add(tx)
        tx = tx.parent
    return savepoints


def _hook_savepoint_rollback(sync: Session) -> None:
    if sync.info.get(_HOOKED):
        return
    sync.info[_HOOKED] = True

    def on_rollback(sess: Session, transaction: Any) -> None:
        # Only clear the dedupe marker when the outer transaction or one of the
        # savepoints that enclosed the queued kick rolls back; unrelated nested
        # rollbacks preserve the earlier outer/sibling callback inside after_commit.
        marker = sess.info.get(_KICKED)
        if marker is None:
            return
        if getattr(transaction, "parent", None) is None or (
            getattr(transaction, "nested", False) and transaction in marker[1]
        ):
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
    marker = sync.info.get(_KICKED)
    if transaction is not None and marker is not None and marker[0] is transaction:
        return
    savepoints: set[Any] = set()
    if isinstance(sync, Session):
        _hook_savepoint_rollback(sync)
        savepoints = _open_savepoints(sync)
    enqueue_after_commit(db, signature(TASK_DELIVER, options={"queue": QUEUE}))
    if transaction is not None:
        sync.info[_KICKED] = (transaction, savepoints)
