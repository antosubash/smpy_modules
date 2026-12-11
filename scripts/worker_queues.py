"""Canonical Celery queue list shared by `make worker` and CI's `bg-tasks` job.

Stdlib-only so both `Makefile` and `.github/workflows/ci.yml` can read the
comma-separated `-Q` argument via `python3 scripts/worker_queues.py` without
booting the Celery app or requiring the project virtualenv.
"""

from __future__ import annotations

# General-purpose worker queues (`make worker` and CI `bg-tasks`).
WORKER_QUEUES: tuple[str, ...] = (
    "default",
    "images",
    "newsletter",
    "events",
    "search",
    "workflows",
    "notifications",
    "celery",
)

# Dedicated queues served by separate worker targets (`worker-imports`,
# `worker-heavy`, `worker-gpu`) rather than the general `worker` target.
DEDICATED_WORKER_QUEUES: frozenset[str] = frozenset(
    {
        "images_imports",
        "images_heavy",
        "images_gpu",
    }
)


def worker_queues_arg() -> str:
    """Return the comma-separated queue list passed to `celery worker -Q`."""
    return ",".join(WORKER_QUEUES)


def main() -> None:
    print(worker_queues_arg())


if __name__ == "__main__":
    main()
