"""The root secret resume tokens are keyed by, in the app and in a worker.

Order: the provider the module installs at startup (the running app's
``settings.secret_key``), then ``SM_SECRET_KEY`` in the environment, then the
``.env`` the framework's ``BootstrapSettings`` locates (an explicit value
only, never its placeholder default), then the stored ``host.secret_key`` row
(a worker that never builds the app). With none of them it refuses: a token
minted under a guessed key could never be verified later.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from functools import lru_cache

__all__ = ["SecretMissing", "resolve_secret", "set_secret_provider"]

_provider: Callable[[], str] | None = None


class SecretMissing(RuntimeError):  # noqa: N818 - reads as the condition it is
    """No root secret could be found."""


def set_secret_provider(provider: Callable[[], str] | None) -> None:
    """Install (or, with ``None``, remove) the live-secret source."""
    global _provider
    _provider = provider


@lru_cache(maxsize=1)
def _dotenv_secret() -> str:
    try:
        from simple_module_hosting.config.bootstrap_settings import BootstrapSettings

        boot = BootstrapSettings()
    except Exception:
        return ""
    return boot.secret_key if "secret_key" in boot.model_fields_set else ""


def _stored_secret() -> str:
    """The ``host.secret_key`` row; any failure to read it is "no row"."""
    try:
        from background_tasks.core import sync_db
        from simple_module_db.queries.stored_settings import get_overrides_sync

        with sync_db.sync_session() as session:
            row = get_overrides_sync(session, "host").get("secret_key")
    except Exception:
        return ""
    return row[0] if row else ""


def resolve_secret() -> str:
    secret = (
        (_provider() if _provider is not None else "")
        or os.environ.get("SM_SECRET_KEY", "")
        or _dotenv_secret()
        or _stored_secret()
    )
    if not secret:
        raise SecretMissing(
            "no secret key: set SM_SECRET_KEY, or boot the app once so host.secret_key is stored"
        )
    return secret
