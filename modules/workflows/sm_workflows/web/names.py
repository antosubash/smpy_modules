"""Display names for the users the console shows (run initiators, wait bindings)."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from fastapi import Request
from simple_module_core.access.user_directory import (
    NullUserDirectory,
    get_user_directory,
    resolve_user_labels,
)

__all__ = ["user_labels"]

logger = logging.getLogger(__name__)


async def user_labels(
    request: Request | None, db: Any, ids: Iterable[str | None]
) -> dict[str, str]:
    """``{user id: label}`` for the ids the directory knows, in one batch call.

    Names are decoration: no request, no directory, or a lookup that raises gives
    ``{}`` (callers show the stored id), and a failed statement rolls back only
    its own savepoint, so the page's session stays usable."""
    wanted = sorted({i for i in ids if i})
    if request is None or not wanted:
        return {}
    directory = get_user_directory(request.app)
    if isinstance(directory, NullUserDirectory):
        return {}
    try:
        await db.flush()  # a caller's own pending write fails here, not as a name failure
        async with db.begin_nested():
            return await resolve_user_labels(directory, db, wanted)
    except Exception as exc:  # names are optional: never fail the page
        # Class name only: a SQL error's text can carry bound parameters (user ids).
        logger.warning("workflow user names unavailable: %s", type(exc).__name__)
        return {}
