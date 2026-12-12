"""Optional notifications integration constants for Events."""

from __future__ import annotations

from typing import Final

__all__ = [
    "MODULE_NOTIFICATIONS",
    "NOTIF_CHANGED_FIELDS",
    "NOTIF_CHANGE_GROUPS",
    "NOTIF_KIND_EVENT_CANCELLED",
    "NOTIF_KIND_EVENT_CHANGED",
    "NOTIF_KIND_REGISTRATION_CONFIRMED",
    "NOTIF_KIND_SPECS",
    "NOTIF_LABEL_EVENT_CANCELLED",
    "NOTIF_LABEL_EVENT_CHANGED",
    "NOTIF_LABEL_KEY_EVENT_CANCELLED",
    "NOTIF_LABEL_KEY_EVENT_CHANGED",
    "NOTIF_LABEL_KEY_REGISTRATION_CONFIRMED",
    "NOTIF_LABEL_REGISTRATION_CONFIRMED",
    "OPTIONAL_DEPENDS_ON",
]

MODULE_NOTIFICATIONS: Final = "Notifications"
OPTIONAL_DEPENDS_ON: Final = (MODULE_NOTIFICATIONS,)

NOTIF_KIND_REGISTRATION_CONFIRMED: Final = "events.registration_confirmed"
NOTIF_LABEL_KEY_REGISTRATION_CONFIRMED: Final = "events.notifications.registration_confirmed"
NOTIF_LABEL_REGISTRATION_CONFIRMED: Final = "Registration confirmed"

NOTIF_KIND_EVENT_CHANGED: Final = "events.event_changed"
NOTIF_LABEL_KEY_EVENT_CHANGED: Final = "events.notifications.event_changed"
NOTIF_LABEL_EVENT_CHANGED: Final = "Event changed"

NOTIF_KIND_EVENT_CANCELLED: Final = "events.event_cancelled"
NOTIF_LABEL_KEY_EVENT_CANCELLED: Final = "events.notifications.event_cancelled"
NOTIF_LABEL_EVENT_CANCELLED: Final = "Event cancelled"

NOTIF_KIND_SPECS: Final[tuple[tuple[str, str, str, bool], ...]] = (
    (
        NOTIF_KIND_REGISTRATION_CONFIRMED,
        NOTIF_LABEL_KEY_REGISTRATION_CONFIRMED,
        NOTIF_LABEL_REGISTRATION_CONFIRMED,
        False,
    ),
    (
        NOTIF_KIND_EVENT_CHANGED,
        NOTIF_LABEL_KEY_EVENT_CHANGED,
        NOTIF_LABEL_EVENT_CHANGED,
        True,
    ),
    (
        NOTIF_KIND_EVENT_CANCELLED,
        NOTIF_LABEL_KEY_EVENT_CANCELLED,
        NOTIF_LABEL_EVENT_CANCELLED,
        False,
    ),
)

NOTIF_CHANGE_GROUPS: Final[tuple[tuple[frozenset[str], str], ...]] = (
    (frozenset({"times", "rrule"}), "schedule"),
    (
        frozenset(
            {"venue_name", "address", "online_url", "attendance_mode", "latitude", "longitude"}
        ),
        "location",
    ),
    (frozenset({"texts"}), "details"),
)

NOTIF_CHANGED_FIELDS: Final[frozenset[str]] = frozenset().union(
    *(fields for fields, _ in NOTIF_CHANGE_GROUPS)
)
