"""Test helpers for hosts that call ``notify()``."""

from __future__ import annotations

from sm_notifications.testing.fake import CapturedNotification, CapturedNotifications

__all__ = ["CapturedNotification", "CapturedNotifications"]
