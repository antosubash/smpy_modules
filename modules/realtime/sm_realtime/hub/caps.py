"""Per-process connection limits with atomic acquisition on the app loop."""

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sm_realtime.core.settings import RealtimeSettings


class StreamCaps:
    def __init__(self) -> None:
        self._users: Counter[str] = Counter()
        self._tenants: Counter[str] = Counter()
        self._ips: Counter[str] = Counter()

    def try_acquire(
        self, user: str, tenant: str, ip: str, limits: "RealtimeSettings"
    ) -> str | None:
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
