"""Realtime push of the unread count."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any


def after_commit(db: Any, user_ids: Collection[str]) -> None:
    """Stub: Task 6 registers an on-commit realtime broadcast per user here."""
