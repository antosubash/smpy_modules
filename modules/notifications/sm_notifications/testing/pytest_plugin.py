"""pytest plugin (``pytest11`` entry point ``sm_notifications``).

- ``captured_notifications``: records every notification ``notify()`` creates
  during the test, as :class:`~sm_notifications.testing.CapturedNotification`.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from sm_notifications.testing.fake import CapturedNotifications


@pytest.fixture
def captured_notifications() -> Iterator[CapturedNotifications]:
    from sm_notifications.contracts import _observers
    from sm_notifications.testing.fake import CapturedNotifications

    fake = CapturedNotifications()
    _observers.observers.append(fake.record)
    try:
        yield fake
    finally:
        _observers.observers.remove(fake.record)
