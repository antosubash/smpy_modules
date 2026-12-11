"""SQLModel tables owned by ``simple_module_notifications``."""

from __future__ import annotations

from sm_notifications.models._base import Base
from sm_notifications.models.delivery import Delivery
from sm_notifications.models.notification import Notification
from sm_notifications.models.preference import Preference, UserSettings

__all__ = ["Base", "Delivery", "Notification", "Preference", "UserSettings"]
