"""Kick the deliver task once the caller's transaction commits."""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import event
from sqlalchemy.orm import Session

from sm_webhooks.core.constants import QUEUE, TASK_DELIVER

_KICKED: Final = "sm_webhooks.kicked"
_HOOKED: Final = "sm_webhooks.kick_hooked"


def _open_savepoints(sync: Session) -> set[Any]:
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
        marker = sess.info.get(_KICKED)
        if marker is None:
            return
        # Clear only if the outer transaction rolled back or a savepoint that
        # wrapped the kick itself rolled back; unrelated inner savepoint
        # rollbacks must preserve the marker so the outer commit still kicks once.
        if getattr(transaction, "parent", None) is None or (
            getattr(transaction, "nested", False) and transaction in marker[1]
        ):
            sess.info.pop(_KICKED, None)

    event.listen(sync, "after_soft_rollback", on_rollback)


def kick_after_commit(db: Any) -> None:
    """Enqueue ``webhooks.deliver`` on ``db``'s outer commit, at most once per transaction."""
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
