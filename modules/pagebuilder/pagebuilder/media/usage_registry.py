"""Registry of sibling-module media-usage checkers (#452).

Sibling modules (such as News) can reference PageBuilder media URLs inside their
own content tables. Registering a :class:`MediaUsageChecker` lets PageBuilder's
media detail view and checked-delete endpoint discover those references without
PageBuilder importing any sibling module.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class MediaUsageRef:
    """One external (sibling-module) reference to a PageBuilder media asset."""

    kind: str
    """Machine-readable kind, e.g. ``"news_article"``."""
    id: str | int
    title: str
    url: str
    """Admin URL where an editor can inspect or detach the reference."""
    draft_only: bool = False


@runtime_checkable
class MediaUsageChecker(Protocol):
    """Contributor queried whenever PageBuilder checks whether an asset is in use."""

    name: str
    """Unique contributor name matching ``[a-z][a-z0-9_]*`` (e.g. ``"news"``)."""

    async def find_usages(
        self,
        db: AsyncSession,
        urls: Sequence[str],
        *,
        tenant_id: str,
        limit: int = 20,
        permissions: frozenset[str] | None = None,
    ) -> tuple[list[MediaUsageRef], int]:
        """Return ``(first limit visible refs, total)`` in ``tenant_id`` matching ``urls``.

        When ``permissions`` is a ``frozenset`` (the acting principal's resolved
        permissions), the checker must still include unauthorized items in
        ``total`` so deletion remains blocked, while omitting their details
        from the returned refs list. ``None`` means an unrestricted system call.
        """
        ...


class MediaUsageRegistry:
    """Per-app registry of :class:`MediaUsageChecker` contributors."""

    def __init__(self) -> None:
        self._checkers: dict[str, MediaUsageChecker] = {}

    def register(self, checker: MediaUsageChecker) -> None:
        name = checker.name
        if not _NAME_PATTERN.match(name):
            raise ValueError(
                f"media usage checker name {name!r} must match {_NAME_PATTERN.pattern}"
            )
        if name in self._checkers:
            raise ValueError(f"media usage checker {name!r} is already registered")
        self._checkers[name] = checker

    def get(self, name: str) -> MediaUsageChecker | None:
        return self._checkers.get(name)

    def all(self) -> list[MediaUsageChecker]:
        return [self._checkers[name] for name in sorted(self._checkers)]

    def __len__(self) -> int:
        return len(self._checkers)
