"""DB-backed settings and per-app service container for ``sm_webhooks``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field
from simple_module_core.settings.settings_base import DbBackedSettings

from sm_webhooks.core import constants
from sm_webhooks.core.tenancy._mode import TenancyMode


class WebhooksSettings(DbBackedSettings):
    """Host-configurable webhook delivery settings (stored in the database)."""

    enabled: bool = Field(
        default=True,
        description="Master switch for outbound webhook delivery.",
    )
    allow_http_localhost: bool = Field(
        default=False,
        description="Allow http://localhost or http://127.0.0.1 webhook URLs (development only).",
    )
    max_consecutive_failures: int = Field(
        default=constants.DEFAULT_MAX_CONSECUTIVE_FAILURES,
        ge=1,
        le=100,
        description="Auto-disable an endpoint after this many consecutive dead deliveries.",
    )
    retention_days: int = Field(
        default=constants.DEFAULT_RETENTION_DAYS,
        ge=1,
        le=365,
        description="Delete webhook delivery logs older than this many days.",
    )
    secret_rotation_grace_hours: int = Field(
        default=constants.DEFAULT_ROTATION_GRACE_HOURS,
        ge=0,
        le=168,
        description="Hours the previous signing secret remains active after rotation.",
    )
    request_timeout_seconds: float = Field(
        default=constants.SEND_TIMEOUT_SECONDS,
        ge=1.0,
        le=30.0,
        description="Per-attempt HTTP request timeout in seconds.",
    )


@dataclass
class WebhooksServices:
    settings: WebhooksSettings
    tenancy: TenancyMode = TenancyMode.SINGLE
    tenant_header: str | None = None


_services: WebhooksServices = WebhooksServices(settings=WebhooksSettings())


def install(services: WebhooksServices) -> WebhooksServices:
    """Install the active services container for the current process."""
    global _services
    _services = services
    return services


def get_services() -> WebhooksServices:
    """Return the active services container."""
    return _services


def get_app_services(app: Any) -> WebhooksServices:
    """Read the services container off ``app.state.sm_webhooks``, or the process default."""
    services = getattr(getattr(app, "state", None), constants.PACKAGE, None)
    return services if isinstance(services, WebhooksServices) else _services


def settings_for_worker() -> WebhooksSettings:
    """Read ``WebhooksSettings`` in a Celery worker (cached via ``background_tasks``).

    Never silently falls back to default ``enabled=True`` when settings hydration
    fails, so a transient DB/cache outage cannot override an administrator's
    kill switch or retention policy.
    """
    from background_tasks import settings_for

    return settings_for(WebhooksSettings, constants.PACKAGE)


def host_secret(app: Any) -> str:
    """Read the running app's ``secret_key`` for encrypting stored webhook secrets."""
    host = getattr(getattr(app, "state", None), "host", None)
    host_settings = getattr(host, "settings", None)
    secret = getattr(host_settings, "secret_key", None)
    if secret:
        return str(secret)
    sm = getattr(getattr(app, "state", None), "sm", None)
    sm_settings = getattr(sm, "settings", None)
    secret = getattr(sm_settings, "secret_key", None)
    return str(secret) if secret else ""
