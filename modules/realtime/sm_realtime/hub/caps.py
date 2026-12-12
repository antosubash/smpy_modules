"""Connection limits: per-process counters by default, or shared semaphore leases."""

from __future__ import annotations

import logging
from collections import Counter
from typing import TYPE_CHECKING

from simple_module_core.runtime.leases import Lease, LeaseBackend, semaphore

if TYPE_CHECKING:
    from sm_realtime.core.settings import RealtimeSettings

logger = logging.getLogger(__name__)
LEASE_TTL_MULTIPLIER = 3


def lease_ttl(heartbeat_seconds: float) -> float:
    """Lease TTL wide enough to survive transient jitter between heartbeats."""
    return float(heartbeat_seconds) * LEASE_TTL_MULTIPLIER


async def _release_leases(leases: tuple[Lease, ...] | list[Lease]) -> None:
    for held in reversed(leases):
        try:
            await held.release()
        except (TimeoutError, ConnectionError):
            logger.warning("Failed to release realtime cap lease %r", held.name)


class CapHold:
    """Acquired cap slots for one stream, released idempotently on close."""

    def __init__(
        self,
        *,
        local: tuple[StreamCaps, str, str, str] | None = None,
        leases: tuple[Lease, ...] = (),
    ) -> None:
        self._local = local
        self._leases = leases
        self._released = False

    @property
    def distributed(self) -> bool:
        return bool(self._leases)

    async def refresh(self) -> bool:
        """Extend distributed leases on heartbeat. Returns False if any lease is lost."""
        if self._released:
            return False
        for held in self._leases:
            try:
                ok = await held.refresh()
            except (TimeoutError, ConnectionError):
                logger.warning("Failed to refresh realtime cap lease %r", held.name)
                return False
            if not ok:
                return False
        return True

    async def release(self) -> None:
        """Release all acquired slots (safe to call more than once)."""
        if self._released:
            return
        self._released = True
        if self._local is not None:
            caps, user, tenant, ip = self._local
            caps.release(user, tenant, ip)
            return
        await _release_leases(self._leases)


class StreamCaps:
    def __init__(self, *, backend: LeaseBackend | None = None) -> None:
        self._backend = backend
        self._users: Counter[str] = Counter()
        self._tenants: Counter[str] = Counter()
        self._ips: Counter[str] = Counter()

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
        if not limits.cross_replica_caps:
            limited = self.try_acquire(user, tenant, ip, limits)
            if limited is not None:
                return None, limited
            return CapHold(local=(self, user, tenant, ip)), None

        ttl = lease_ttl(limits.heartbeat_seconds)
        specs = (
            ("user", f"realtime:cap:user:{user}", limits.max_streams_per_user),
            ("tenant", f"realtime:cap:tenant:{tenant}", limits.max_streams_per_tenant),
            ("ip", f"realtime:cap:ip:{ip}", limits.max_streams_per_ip),
        )
        acquired: list[Lease] = []
        try:
            for kind, name, capacity in specs:
                held = semaphore(
                    name,
                    slots=capacity,
                    ttl=ttl,
                    blocking=False,
                    backend=self._backend,
                )
                if not await held.acquire():
                    await _release_leases(acquired)
                    return None, kind
                acquired.append(held)
        except BaseException:
            await _release_leases(acquired)
            raise
        return CapHold(leases=tuple(acquired)), None
