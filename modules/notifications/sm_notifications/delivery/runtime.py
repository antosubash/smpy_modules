"""What a delivery pass asks of the host: who a user is, and what the site's address is.

A :class:`DeliveryRuntime` is the one seam between the worker and the framework, as
``sm_events.reminders.runtime`` is for reminders. :func:`web_runtime` answers from an app (the
live one, or the headless one :mod:`sm_notifications.delivery.worker_app` builds in a Celery
worker). :meth:`~DeliveryRuntime.lookup` hands back the address of every recipient it can
*prove* is active, verified (or not tracked as unverified) and a member of the tenant; every
other one gets the reason it is skipped.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from typing import Any, Protocol

from simple_module_core.access.tenancy import tenant_member_ids
from simple_module_core.access.user_directory import DirectoryUser, get_user_directory

from sm_notifications.core import constants
from sm_notifications.core.settings import NotificationsSettings, current_settings, origin_of
from sm_notifications.core.tenancy import DEFAULT_TENANT, TenancyMode, mode_of
from sm_notifications.core.tokens import host_secret

__all__ = ["DeliveryRuntime", "Lookup", "RuntimeFor", "web_runtime"]


@dataclass(frozen=True)
class Lookup:
    emails: dict[str, str] = field(default_factory=dict)
    """``user_id -> address`` for the recipients who may be mailed."""
    skipped: dict[str, str] = field(default_factory=dict)
    """``user_id -> error code`` for everyone else."""


class DeliveryRuntime(Protocol):
    @property
    def public_base_url(self) -> str: ...

    @property
    def locale(self) -> str:
        """The host's default locale: users have no stored one."""
        ...

    @property
    def settings(self) -> NotificationsSettings:
        """The module settings of the app the runtime answers from."""
        ...

    @property
    def signing_secret(self) -> str:
        """The host's runtime signing secret (``""`` when unavailable)."""
        ...

    async def lookup(self, db: Any, *, tenant_id: str, user_ids: Collection[str]) -> Lookup: ...


RuntimeFor = Callable[[Any], Awaitable[DeliveryRuntime | None]]
"""How a sweep gets the runtime for a session; ``None`` when the host could not be built."""


def _email_reason(user: DirectoryUser) -> str | None:
    if user.email_verified is False:  # None: the provider does not track it (Keycloak)
        return constants.ERR_UNVERIFIED
    if not user.email:
        return constants.ERR_NO_EMAIL
    return None


class _AppRuntime:
    def __init__(self, app: Any) -> None:
        self.app = app

    @property
    def public_base_url(self) -> str:
        return origin_of(self.app)

    @property
    def locale(self) -> str:
        settings = getattr(getattr(self.app.state, "sm", None), "settings", None)
        return str(getattr(settings, "i18n_default_locale", None) or "en")

    @property
    def settings(self) -> NotificationsSettings:
        return current_settings(self.app)

    @property
    def signing_secret(self) -> str:
        return host_secret(self.app)

    async def _members(self, db: Any, tenant_id: str, ids: list[str]) -> set[str]:
        """Everyone on a single-tenant host's one tenant; else the membership store's answer,
        and nobody when there is no store (fail closed)."""
        if tenant_id == DEFAULT_TENANT and mode_of(self.app) is TenancyMode.SINGLE:
            return set(ids)
        members = await tenant_member_ids(self.app, db, tenant_id, ids)
        return set() if members is None else members & set(ids)

    async def lookup(self, db: Any, *, tenant_id: str, user_ids: Collection[str]) -> Lookup:
        ids = sorted(set(user_ids))
        if not ids:
            return Lookup()
        found = await get_user_directory(self.app).get_many(db, ids)
        skipped: dict[str, str] = {}
        active: list[str] = []
        for user_id in ids:
            user = found.get(user_id)
            if user is None:
                skipped[user_id] = constants.ERR_NO_USER
            elif not user.is_active:
                skipped[user_id] = constants.ERR_INACTIVE
            else:
                active.append(user_id)
        members = await self._members(db, tenant_id, active) if active else set()
        emails: dict[str, str] = {}
        for user_id in active:
            if user_id not in members:
                skipped[user_id] = constants.ERR_NOT_MEMBER
            elif (reason := _email_reason(found[user_id])) is not None:
                skipped[user_id] = reason
            else:
                emails[user_id] = found[user_id].email
        return Lookup(emails=emails, skipped=skipped)


def web_runtime(app: Any) -> DeliveryRuntime:
    return _AppRuntime(app)
