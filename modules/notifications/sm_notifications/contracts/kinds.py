"""The process-wide registry of notification kinds."""

from __future__ import annotations

from sm_notifications.contracts.types import NotificationKind
from sm_notifications.core import constants

__all__ = ["all_kinds", "get_kind", "register_kind"]

_REGISTRY: dict[str, NotificationKind] = {}


def register_kind(kind: NotificationKind) -> None:
    """Register ``kind``. An equal re-register is a no-op; a differing one raises.

    The key is ``<module>.<name>``: at most ``KIND_LEN`` characters, with a ``.``.
    """
    key = kind.key
    if len(key) > constants.KIND_LEN or constants.KIND_MODULE_SEP not in key.strip("."):
        raise ValueError(
            f"notification kind key must be <module>.<name>, at most {constants.KIND_LEN} long"
        )
    existing = _REGISTRY.get(kind.key)
    if existing is None:
        _REGISTRY[kind.key] = kind
    elif existing != kind:
        raise ValueError(f"notification kind {kind.key!r} is already registered differently")


def get_kind(key: str) -> NotificationKind:
    """The kind registered under ``key``; ``KeyError`` if there is none."""
    return _REGISTRY[key]


def all_kinds() -> list[NotificationKind]:
    return list(_REGISTRY.values())
