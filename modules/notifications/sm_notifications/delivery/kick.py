"""Kick the deliver task once the caller's transaction commits."""

from __future__ import annotations

from typing import Any


def kick_after_commit(db: Any) -> None:
    """Stub: Task 5 registers an on-commit enqueue of ``TASK_DELIVER`` here."""
