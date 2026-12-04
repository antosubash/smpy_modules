"""Sync publisher entry point reserved for the Redis transport task."""

from .message import RealtimeMessage


def publish_sync(msg: RealtimeMessage) -> bool:
    return False
