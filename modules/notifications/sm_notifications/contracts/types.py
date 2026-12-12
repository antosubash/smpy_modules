"""Types of the public contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Channel = Literal["in_app", "email", "push"]

ALL_CHANNELS: frozenset[Channel] = frozenset({"in_app", "email", "push"})


@dataclass(frozen=True)
class NotificationKind:
    """A category of notification a module declares once at startup.

    ``label_key`` is a locale key the preferences page resolves (falling back
    from the active locale to the host's default locale); ``label`` is an
    optional default text shown when ``label_key`` has no translation in either
    catalogue. A kind that is not ``digestible`` is always sent immediately
    (it still respects "off").
    """

    key: str
    label_key: str
    default_channels: frozenset[Channel] = ALL_CHANNELS
    digestible: bool = True
    label: str = ""
