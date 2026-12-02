"""The dispatcher tick: freeze what is due, then spend the budget in slices (S6, S7, S12).

Runs with no tenant bound: recovers expired leases, freezes due campaigns,
pauses insecure snapshots, opens the global SMTP session only when non-Keila
rows are due, lazily opens per-tenant Keila sessions, and runs slices under
the dispatch lock before finishing completed campaigns.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx

from sm_newsletter.core import constants
from sm_newsletter.core.clock import utcnow
from sm_newsletter.core.errors import DispatchBusy, TransportUnavailable
from sm_newsletter.core.settings import NewsletterSettings
from sm_newsletter.sending.budget import current_budget, minute_wait
from sm_newsletter.sending.deliver import Step, deliver_one
from sm_newsletter.sending.dispatch_keila import (
    KeilaSessionPool,
    due_kinds,
    handle_keila_verdict,
    sending_campaigns_with_list,
)
from sm_newsletter.sending.freeze import Clock, start_due
from sm_newsletter.sending.lock import HeldLock, dispatch_lock
from sm_newsletter.sending.transport import Transport, TransportSession
from sm_newsletter.sending.upkeep import (
    SessionFactory,
    finish_done,
    pause_all_sending,
    pause_insecure,
    recover_expired,
)
from sm_newsletter.tracking.rewrite import Tracking

__all__ = ["HOLDER", "MAX_SLICE_STEPS", "SLICE", "TICK_SECONDS", "TickSummary", "tick"]

logger = logging.getLogger(__name__)

SLICE = 10
MAX_SLICE_STEPS = SLICE * 5
TICK_SECONDS = 50.0
HOLDER = "dispatcher"
Sleep = Callable[[float], Awaitable[object]]


@dataclass
class TickSummary:
    started: int = 0
    spent: int = 0
    skipped: int = 0
    recovered: int = 0
    finished: int = 0
    paused: int = 0
    stopped: str | None = None


@dataclass
class _Run:
    factory: SessionFactory
    settings: NewsletterSettings
    secret: str
    smtp: TransportSession | None
    keila_pool: KeilaSessionPool
    list_unsubscribe: bool
    clock: Clock
    deadline: float
    summary: TickSummary
    tracking: Tracking
    sleep: Sleep

    def late(self) -> bool:
        return time.monotonic() >= self.deadline


async def tick(
    factory: SessionFactory,
    *,
    settings: NewsletterSettings,
    secret: str,
    transport: Transport,
    clock: Clock = utcnow,
    deadline_s: float = TICK_SECONDS,
    lock_wait_s: float = 15,
    sleep: Sleep = asyncio.sleep,
    keila_transport: httpx.AsyncBaseTransport | None = None,
) -> TickSummary:
    """One dispatcher pass; what it did and why it stopped."""
    deadline = time.monotonic() + deadline_s
    summary = TickSummary()
    summary.recovered = await recover_expired(factory, now=clock())
    smtp_only = settings.transport == "smtp"
    summary.started = await start_due(
        factory,
        now=clock(),
        clock=clock,
        require_https=smtp_only,
        default_base_url=settings.keila_default_base_url,
        keila_transport=keila_transport,
    )
    summary.paused += await pause_insecure(factory, now=clock(), keila_only=not smtp_only)
    has_smtp_due, has_keila_due = await due_kinds(factory, now=clock())
    if not (has_smtp_due or has_keila_due):
        summary.stopped = "idle"  # nothing sending, or every row waiting out its backoff
    elif not await _room(factory, settings, clock, deadline, sleep):
        summary.stopped = "budget"  # a capped window neither logs in nor auth-pauses
    if summary.stopped is not None:
        summary.finished = await finish_done(factory, now=clock())
        return summary
    async with AsyncExitStack() as stack:
        smtp: TransportSession | None = None
        if has_smtp_due:
            try:
                smtp = await stack.enter_async_context(transport.session())
            except TransportUnavailable as exc:
                logger.warning("newsletter: the mail relay is unavailable (%s)", exc.stage)
                if exc.stage == "auth":
                    summary.paused += await pause_all_sending(
                        factory,
                        code=constants.PAUSE_SMTP_AUTH,
                        detail=exc.detail,
                        now=clock(),
                        exclude_keila=True,
                    )
                if not has_keila_due:
                    summary.stopped = "relay" if exc.stage == "auth" else "transport_unavailable"
                    return summary
        run = _Run(
            factory=factory,
            settings=settings,
            secret=secret,
            smtp=smtp,
            keila_pool=KeilaSessionPool(
                factory,
                stack,
                default_base_url=settings.keila_default_base_url,
                clock=clock,
                http_transport=keila_transport,
            ),
            list_unsubscribe=transport.supports_list_unsubscribe,
            clock=clock,
            deadline=deadline,
            summary=summary,
            tracking=Tracking(opens=settings.tracking_opens, clicks=settings.tracking_clicks),
            sleep=sleep,
        )
        summary.stopped = await _slices(run, lock_wait_s)
    summary.finished = await finish_done(factory, now=clock())
    return summary


async def _slices(run: _Run, lock_wait_s: float) -> str:
    """Slices until one says why the tick stops."""
    while not run.late():
        try:
            async with dispatch_lock(run.factory, holder=HOLDER, wait_s=lock_wait_s) as lock:
                stopped = await _slice(run, lock)
        except DispatchBusy:
            return "busy"
        if stopped == "budget" and await _room(
            run.factory, run.settings, run.clock, run.deadline, run.sleep
        ):
            continue
        if stopped is not None:
            return stopped
    return "deadline"


async def _room(
    factory: SessionFactory,
    settings: NewsletterSettings,
    clock: Clock,
    deadline: float,
    sleep: Sleep,
) -> bool:
    """Whether a send fits before ``deadline``, after waiting out a full minute
    window (outside the lock, so a test send is not held up)."""
    wait = await minute_wait(factory, settings, now=clock())
    if wait is None or (wait and time.monotonic() + wait >= deadline):
        return False
    if wait:
        await sleep(wait)
    return True


async def _slice(run: _Run, lock: HeldLock) -> str | None:
    """Up to ``min(budget.left, SLICE)`` counted attempts; why the tick stops,
    or ``None`` when the slice is done and the next one may start."""
    budget = await current_budget(run.factory, run.settings, now=run.clock())
    n = min(budget.left, SLICE)
    if n == 0:
        return "budget"
    spent = steps = 0
    campaigns = await sending_campaigns_with_list(run.factory)
    while spent < n:
        if run.late():
            return "deadline"
        if steps >= MAX_SLICE_STEPS:
            return None
        steps += 1
        outcome = await _next(run, lock, campaigns)
        if outcome is None:
            return "idle"
        tenant, list_key, step = outcome
        verdict = step.verdict
        spent += int(step.spent)
        run.summary.spent += int(step.spent)
        run.summary.skipped += int(verdict.action == "skip")
        run.summary.paused += int(verdict.action == "pause")
        if list_key == constants.KEILA_LIST_KEY:
            extra, stop_slice = await handle_keila_verdict(
                run.factory,
                run.keila_pool,
                campaigns,
                tenant=tenant,
                verdict=verdict,
                clock=run.clock,
            )
            run.summary.paused += extra
            if stop_slice:
                return "relay"
        elif verdict.stop_tick:
            if any(c[2] == constants.KEILA_LIST_KEY for c in campaigns):
                run.smtp = None
                campaigns[:] = [c for c in campaigns if c[2] == constants.KEILA_LIST_KEY]
                continue
            return "relay"
    return None


async def _next(
    run: _Run, lock: HeldLock, campaigns: list[tuple[str, int, str]]
) -> tuple[str, str, Step] | None:
    """One recipient of the oldest-started campaign that has one due."""
    while campaigns:
        tenant, campaign_id, list_key = campaigns[0]
        if list_key == constants.KEILA_LIST_KEY:
            sess, paused = await run.keila_pool.get(tenant)
            run.summary.paused += paused
            if sess is None:
                campaigns[:] = [
                    c
                    for c in campaigns
                    if not (c[0] == tenant and c[2] == constants.KEILA_LIST_KEY)
                ]
                continue
            list_unsub = False
        elif run.smtp is None:
            campaigns.pop(0)
            continue
        else:
            sess, list_unsub = run.smtp, run.list_unsubscribe
        step = await deliver_one(
            run.factory,
            sess,
            lock,
            tenant_id=tenant,
            campaign_id=campaign_id,
            secret=run.secret,
            list_unsubscribe=list_unsub,
            clock=run.clock,
            require_https=run.settings.transport == "smtp",
            tracking=run.tracking,
        )
        if step is not None:
            return tenant, list_key, step
        campaigns.pop(0)
    return None
