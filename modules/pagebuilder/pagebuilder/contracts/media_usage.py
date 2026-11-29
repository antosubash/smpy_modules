"""Cross-module media-usage contract (#452).

Another module whose content references PageBuilder media URLs (for example,
News articles holding ``/media/pagebuilder/...`` in a cover image or body block)
implements :class:`MediaUsageChecker` and registers it from its ``on_startup``::

    from pagebuilder.contracts import media_usage
    media_usage.register_media_usage_checker(app, MyChecker())

PageBuilder then queries every registered checker alongside its own pages on
media detail reads and checked deletes, passing the active ``tenant_id`` so
each checker scopes its query to the same tenant.
"""

from __future__ import annotations

from typing import Any

from pagebuilder.media.usage_registry import (
    MediaUsageChecker,
    MediaUsageRef,
    MediaUsageRegistry,
)


def register_media_usage_checker(app: Any, checker: MediaUsageChecker) -> bool:
    """Register *checker* on *app*; returns ``False`` when pagebuilder is not mounted.

    Raises ``ValueError`` for an invalid or duplicate ``checker.name``.
    """
    services = getattr(app.state, "pagebuilder", None)
    registry = getattr(services, "media_usage_checkers", None)
    if not isinstance(registry, MediaUsageRegistry):
        return False
    registry.register(checker)
    return True


__all__ = [
    "MediaUsageChecker",
    "MediaUsageRef",
    "register_media_usage_checker",
]
