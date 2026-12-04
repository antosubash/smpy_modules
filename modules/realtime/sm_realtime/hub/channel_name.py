"""Resolve one Redis channel per installation for web and worker processes.

Both sides derive it from the installation id the framework stores in the
database, so two installs sharing a Redis never hear each other and a worker
always publishes where the web replicas listen.
"""

import logging

from fastapi import FastAPI
from simple_module_hosting.config.installation import (
    ensure_installation_id,
    load_installation_id,
)

from sm_realtime.core.constants import CHANNEL_REDIS
from sm_realtime.core.tenancy import _worker_host_settings

logger = logging.getLogger(__name__)


def realtime_channel(installation_id: str | None) -> str:
    return CHANNEL_REDIS if installation_id is None else f"{CHANNEL_REDIS}.{installation_id}"


async def web_channel(app: FastAPI) -> str:
    try:
        identity = await ensure_installation_id(app.state.sm.settings.database_url)
    except Exception as exc:
        logger.warning("Cannot resolve the installation id (%s)", type(exc).__name__)
        identity = None
    return realtime_channel(identity)


def worker_channel() -> str:
    try:
        identity = load_installation_id(_worker_host_settings().database_url)
    except Exception as exc:
        logger.warning("Cannot resolve the installation id (%s)", type(exc).__name__)
        identity = None
    return realtime_channel(identity)
