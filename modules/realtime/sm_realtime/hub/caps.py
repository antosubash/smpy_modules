"""Connection limits: per-process counters by default, or shared semaphore leases."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from time import monotonic
from typing import TYPE_CHECKING

from simple_module_core.runtime.leases import Lease, LeaseBackend, semaphore

if TYPE_CHECKING:
    from sm_realtime.core.settings import RealtimeSettings

logger = logging.getLogger(__name__)
LEASE_TTL_MULTIPLIER = 3
RELEASE_TIMEOUT_SECONDS = 5.0


class CapBackendUnavailableError(RuntimeError):
    """Raised when the shared lease backend fails during cap acquisition."""


def lease_ttl(heartbeat_seconds: float) -> float:
    """Lease TTL wide enough to survive transient jitter between heartbeats."""
    return float(heartbeat_seconds) * LEASE_TTL_MULTIPLIER


async def _release_one(held: Lease) -> None:
    try:
        await held.release()
    except Exception as exc:
        logger.warning(
            "Failed to release realtime cap lease %r (%s)",
            held.name,
            type(exc).__name__,
        )


async def _release_leases_once(leases: tuple[Lease, ...] | list[Lease]) -> None:
    await asyncio.gather(*(_release_one(held) for held in reversed(leases)))


async def _await_release_task(task: asyncio.Task[None]) -> None:
    """Finish distributed lease release even if the caller is cancelled."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RELEASE_TIMEOUT_SECONDS
    cancelled = False
    try:
        while not task.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                logger.warning("Timed out releasing realtime cap leases")
                break
            try:
                async with asyncio.timeout(remaining):
                    await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
            except TimeoutError:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                logger.warning("Timed out releasing realtime cap leases")
                break
    finally:
        if cancelled:
            raise asyncio.CancelledError


async def _rollback_leases(leases: list[Lease]) -> None:
    if not leases:
        return
    task = asyncio.create_task(_release_leases_once(tuple(leases)))
    await _await_release_task(task)


class CapHold:
    """Acquired cap slots for one stream, released idempotently on close."""

    def __init__(
        self,
        *,
        local: tuple[StreamCaps, str, str, str] | None = None,
        leases: tuple[Lease, ...] = (),
        ttl: float | None = None,
        acquired_at: float | None = None,
        refresh_budget: float | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._local = local
        self._leases = leases
        self._ttl = ttl
        self._acquired_at = acquired_at
        self._expires_at = (
            acquired_at + ttl if acquired_at is not None and ttl is not None else None
        )
        self._refresh_budget = refresh_budget
        self._clock = clock
        self._released = False
        self._release_task: asyncio.Task[None] | None = None

    @property
    def distributed(self) -> bool:
        return bool(self._leases)

    @property
    def acquired_at(self) -> float | None:
        return self._acquired_at

    def remaining_ttl(self) -> float | None:
        """Conservative seconds remaining before the earliest lease can expire."""
        if self._expires_at is None:
            return None
        return max(0.0, self._expires_at - self._clock())

    async def refresh(self) -> bool:
        """Extend distributed leases on heartbeat. Returns False if any lease is lost."""
        if self._released or self._release_task is not None:
            return False
        started = self._clock()
        budget = self._refresh_budget
        for held in self._leases:
            try:
                if budget is not None:
                    remaining = budget - (self._clock() - started)
                    if remaining <= 0:
                        logger.warning("Timed out refreshing realtime cap lease %r", held.name)
                        return False
                    async with asyncio.timeout(remaining):
                        ok = await held.refresh()
                else:
                    ok = await held.refresh()
            except Exception as exc:
                logger.warning(
                    "Failed to refresh realtime cap lease %r (%s)",
                    held.name,
                    type(exc).__name__,
                )
                return False
            if not ok:
                return False
        if budget is not None and (self._clock() - started) >= budget:
            logger.warning("Realtime cap refresh exceeded budget")
            return False
        if self._ttl is not None:
            self._expires_at = started + self._ttl
        return True

    async def release(self) -> None:
        """Release all acquired slots (safe to call more than once)."""
        if self._released:
            return
        if self._local is not None:
            self._released = True
            caps, user, tenant, ip = self._local
            caps.release(user, tenant, ip)
            return
        if self._release_task is None:
            self._release_task = asyncio.create_task(_release_leases_once(self._leases))
        try:
            await _await_release_task(self._release_task)
        finally:
            if self._release_task.done():
                self._released = True


class StreamCaps:
    def __init__(
        self,
        *,
        backend: LeaseBackend | None = None,
        namespace: str | None = None,
        cross_replica: bool | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._backend = backend
        self._namespace = namespace
        self._cross_replica = cross_replica
        self._namespace_missing = False
        self._clock = clock
        self._users: Counter[str] = Counter()
        self._tenants: Counter[str] = Counter()
        self._ips: Counter[str] = Counter()

    def configure(self, *, cross_replica: bool, namespace: str | None = None) -> None:
        """Snapshot startup enforcement mode and installation namespace."""
        self._cross_replica = cross_replica
        self._namespace = namespace
        self._namespace_missing = cross_replica and not namespace

    def try_acquire(self, user: str, tenant: str, ip: str, limits: RealtimeSettings) -> str | None:
        if self._users[user] >= limits.max_streams_per_user:
            return "user"
        if self._tenants[tenant] >= limits.max_streams_per_tenant:
            return "tenant"
        if self._ips[ip] >= limits.max_streams_per_ip:
            return "ip"
        self._users[user] += 1
        self._tenants[tenant] += 1
        self._ips[ip] += 1
        return None

    def release(self, user: str, tenant: str, ip: str) -> None:
        for counts, key in ((self._users, user), (self._tenants, tenant), (self._ips, ip)):
            counts[key] -= 1
            if counts[key] <= 0:
                del counts[key]

    async def acquire(
        self, user: str, tenant: str, ip: str, limits: RealtimeSettings
    ) -> tuple[CapHold, None] | tuple[None, str]:
        use_distributed = (
            limits.cross_replica_caps if self._cross_replica is None else self._cross_replica
        )
        if not use_distributed:
            limited = self.try_acquire(user, tenant, ip, limits)
            if limited is not None:
                return None, limited
            return CapHold(local=(self, user, tenant, ip)), None

        if self._namespace_missing:
            raise CapBackendUnavailableError(
                "Installation identity unavailable for cross-replica stream caps"
            )

        heartbeat = float(limits.heartbeat_seconds)
        ttl = lease_ttl(heartbeat)
        prefix = f"realtime:{self._namespace}:cap" if self._namespace else "realtime:cap"
        specs = (
            ("user", f"{prefix}:user:{user}", limits.max_streams_per_user),
            ("tenant", f"{prefix}:tenant:{tenant}", limits.max_streams_per_tenant),
            ("ip", f"{prefix}:ip:{ip}", limits.max_streams_per_ip),
        )
        started = self._clock()
        acquired: list[Lease] = []
        try:
            for kind, name, capacity in specs:
                remaining = heartbeat - (self._clock() - started)
                if remaining <= 0:
                    raise TimeoutError("realtime cap acquisition exceeded budget")
                held = semaphore(
                    name,
                    slots=capacity,
                    ttl=ttl,
                    blocking=False,
                    backend=self._backend,
                )
                # Track before awaiting so errors/cancellation after reservation roll back.
                acquired.append(held)
                async with asyncio.timeout(remaining):
                    ok = await held.acquire(raise_on_error=True)
                if not ok:
                    acquired.pop()
                    to_rollback = list(acquired)
                    acquired.clear()
                    await _rollback_leases(to_rollback)
                    return None, kind
            if (self._clock() - started) >= heartbeat:
                raise TimeoutError("realtime cap acquisition exceeded budget")
        except Exception as exc:
            to_rollback = list(acquired)
            acquired.clear()
            await _rollback_leases(to_rollback)
            raise CapBackendUnavailableError(
                f"Failed to acquire realtime cap lease ({type(exc).__name__})"
            ) from exc
        except BaseException:
            to_rollback = list(acquired)
            acquired.clear()
            await _rollback_leases(to_rollback)
            raise
        return CapHold(
            leases=tuple(acquired),
            ttl=ttl,
            acquired_at=started,
            refresh_budget=heartbeat,
            clock=self._clock,
        ), None
