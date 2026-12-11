"""The Celery worker runtimes, and how their copies may differ.

Split out of ``parity_families.py``, which appends these to ``FAMILIES``; the rules there apply
here: an allowance is a decision, and says why.

A worker never builds the web app: notifications, search and newsletter share the full
eager-capable worker runtime (``core/worker.py``), and all four including events share the
same per-process engine lifecycle (``_config``, ``worker_session_factory``, ``_forget``,
``reset_worker_runtime``). Events' reminders and notifications' delivery also share the
same cached headless app for the user directory (``worker_app.py``). Notifications'
``runtime.py`` is not a copy of events': events resolves principals for access checks,
notifications only addresses and skip reasons, so the two share a role, not code.
"""

from __future__ import annotations

from parity_support import Copy, Family

WORKER_FAMILIES: tuple[Family, ...] = (
    Family(
        "worker runtime",
        (
            Copy(
                "modules/notifications/sm_notifications/core/worker.py",
                {"sm_notifications": "MODULE"},
                messages=(
                    "notifications: eager task failed",
                    "notifications-eager-task",
                ),
            ),
            Copy(
                "modules/search/sm_search/core/worker.py",
                {"sm_search": "MODULE"},
                messages=(
                    "search: eager task failed",
                    "search-eager-task",
                ),
            ),
            Copy(
                "modules/newsletter/sm_newsletter/core/worker.py",
                {"sm_newsletter": "MODULE"},
                messages=(
                    "newsletter: eager task failed",
                    "newsletter-eager-task",
                ),
            ),
        ),
        differ={
            "worker_session_factory": "notifications and search bind live account principals "
            "(#430); newsletter workers do not resolve account access",
        },
    ),
    Family(
        "worker engine lifecycle",
        (
            Copy("modules/events/sm_events/core/worker.py", {"sm_events": "MODULE"}),
            Copy(
                "modules/notifications/sm_notifications/core/worker.py",
                {"sm_notifications": "MODULE"},
            ),
            Copy("modules/search/sm_search/core/worker.py", {"sm_search": "MODULE"}),
            Copy("modules/newsletter/sm_newsletter/core/worker.py", {"sm_newsletter": "MODULE"}),
        ),
        shared=("_config", "worker_session_factory", "_forget", "reset_worker_runtime"),
        differ={
            "worker_session_factory": "events, notifications and search bind live account "
            "principals (#430); newsletter workers do not resolve account access",
        },
    ),
    Family(
        "headless worker app",
        (
            Copy(
                "modules/events/sm_events/reminders/worker_app.py",
                {"sm_events": "MODULE", "ReminderRuntime": "Runtime"},
                messages=(
                    "events: could not read %s settings for the worker (%s)",
                    "events: the reminder worker runtime is unavailable (%s)",
                ),
            ),
            Copy(
                "modules/notifications/sm_notifications/delivery/worker_app.py",
                {"sm_notifications": "MODULE", "DeliveryRuntime": "Runtime"},
                messages=(
                    "notifications: could not read %s settings for the worker (%s)",
                    "notifications: the delivery worker runtime is unavailable (%s)",
                ),
                own={
                    "_hydrate_services": "notifications reads its settings and public origin "
                    "from its own services container, which the headless app must hold "
                    "(never installed process-wide) before each tick",
                    "delivery_runtime": "an eager task in the web process uses the live "
                    "app; only a worker builds the headless one",
                },
            ),
        ),
        differ={
            "TTL_SECONDS": "each module keeps the TTL with its own constants",
            "_hydrate": "notifications hydrates through `_hydrate_services`",
            "__all__": "notifications also exports `delivery_runtime`",
        },
    ),
)
