"""The website-submission hooks of :class:`~sm_records.module.RecordsModule`
(#101), split out for the 300-line cap: the outbox handler and the static rate
limit. The routes and their exemptions stay with the module's other routes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from simple_module_core.eventing.events import EventBus
from simple_module_core.web.csp import CspSourceRegistry
from simple_module_core.web.rate_limit import RateLimitRegistry, RateLimitRule

from sm_records.core import constants

if TYPE_CHECKING:
    from fastapi import FastAPI

__all__ = ["SubmissionHooks"]


class SubmissionHooks:
    settings: Any
    """The composing module's settings, which the outbox handler reads."""

    def register_event_handlers(self, bus: EventBus, app: FastAPI | None = None) -> None:
        """The outbox handler that mails a website submission's notification,
        when the host delivers durably. Registered whatever ``app`` is: the
        outbox worker builds modules with ``app=None`` and still has to know
        the handler. See :mod:`sm_records.public_submissions.mail_runner`.

        A newsletter's confirmation has no durable handler on purpose: its
        links need the host's ``secret_key``, which the worker does not have
        (:mod:`sm_records.public_submissions.confirmation`)."""
        from sm_records.public_submissions.mail_runner import (
            HANDLER_NAME,
            NotificationDue,
            durable_handler,
        )

        bus.subscribe_durable(NotificationDue, durable_handler(self), name=HANDLER_NAME)

        from sm_records.core.search_source import register_search_event_handlers

        register_search_event_handlers(bus, app)

    def register_search_sources(self, app: FastAPI) -> None:
        from sm_records.core.search_source import register_search_source_if_installed

        register_search_source_if_installed(app)

    def register_rate_limits(self, registry: RateLimitRegistry) -> None:
        """A static backstop on the anonymous form definition. Submits are
        limited by the module itself, at rates that are settings."""
        registry.add_prefix(
            constants.PUBLIC_SUBMISSIONS_API_PREFIX,
            RateLimitRule("60/minute", key="ip", methods=frozenset({"GET"})),
        )

    def register_csp_sources(self, registry: CspSourceRegistry) -> None:
        """Contribute the active CAPTCHA provider's ``frame-src`` and ``connect-src``
        origins to the host's CSP (#409). Evaluated per response from hydrated
        settings so turning a provider on or off takes effect without a restart."""
        from sm_records.public_submissions.captcha import csp_sources

        registry.add_provider(csp_sources)
