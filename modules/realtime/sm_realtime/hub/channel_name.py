"""Resolve one Redis channel per installation for web and worker processes.

Both sides use the installation ID stored by the framework. Redis delivery
requires an installation ID.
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


def realtime_channel(installation_id: str | None) -> str | None:
    return f"{CHANNEL_REDIS}.{installation_id}" if installation_id else None


async def web_installation_id(app: FastAPI) -> str | None:
    database_url = getattr(app.state.sm.settings, "database_url", None)
    if not database_url:
        return None
    try:
        return await ensure_installation_id(database_url)
    except Exception as exc:
        logger.warning("Cannot resolve the installation id (%s)", type(exc).__name__)
        return None


async def web_channel(app: FastAPI) -> str | None:
    return realtime_channel(await web_installation_id(app))


def worker_channel() -> str | None:
    try:
        identity = load_installation_id(_worker_host_settings().database_url)
    except Exception as exc:
        logger.warning("Cannot resolve the installation id (%s)", type(exc).__name__)
        identity = None
    return realtime_channel(identity)
