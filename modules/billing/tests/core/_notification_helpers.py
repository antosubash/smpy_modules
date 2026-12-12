"""Shared helpers for billing notification tests."""

from __future__ import annotations

import builtins
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sm_billing.contracts.provider import SubscriptionSnapshot

from tests.conftest import MODULES

NOTIF_MODULES = [*MODULES, "BackgroundTasks", "realtime", "Notifications"]
DEFAULT_PERIOD_END = datetime(2026, 12, 1, tzinfo=UTC)


def notif_snap(
    subject: str,
    *,
    sub_id: str = "sub_notif_1",
    status: str = "active",
    cancel_at_period_end: bool = False,
    period_end: datetime | None = DEFAULT_PERIOD_END,
) -> SubscriptionSnapshot:
    return SubscriptionSnapshot(
        id=sub_id,
        customer_id=f"cus_{sub_id}",
        tenant_id=subject,
        status=status,
        price_id="price_team_m",
        quantity=1,
        trial_end=None,
        current_period_end=period_end,
        cancel_at_period_end=cancel_at_period_end,
    )


def make_import_blocker() -> Callable[..., Any]:
    real_import = builtins.__import__

    def _block(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sm_notifications.contracts" or name.startswith("sm_notifications."):
            raise ImportError("notifications not installed")
        return real_import(name, *args, **kwargs)

    return _block
