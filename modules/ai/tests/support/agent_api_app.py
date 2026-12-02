"""Test harness for ``/api/ai/agents`` and ``/api/ai/threads/*`` integration tests.

Uses a real async SQLite database with ``ai_threads`` and ``ai_messages`` tables,
installs the fail-closed tenancy guard, and supports per-request user/tenant/role/
permission switching via ``X-Test-*`` headers.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from simple_module_db.engine.deps import get_db
from sm_ai.core import constants, services, tenancy
from sm_ai.core.settings import AiSettings
from sm_ai.core.tenancy._mode import TenancyMode
from sm_ai.models._base import Base
from sm_ai.web.endpoints.agents import router as agents_router
from sm_ai.web.endpoints.threads import router as threads_router
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware


class HeaderAuthMiddleware(BaseHTTPMiddleware):
    """Sets user, roles, permissions, and tenant_id from ``X-Test-*`` headers."""

    async def dispatch(self, request, call_next):
        user_id = request.headers.get("X-Test-User")
        if user_id:
            roles = [r for r in request.headers.get("X-Test-Roles", "").split(",") if r]
            perms = {p for p in request.headers.get("X-Test-Perms", "").split(",") if p}
            request.state.user = SimpleNamespace(
                id=user_id, email=f"{user_id}@example.com", name=user_id, roles=roles
            )
            request.state.resolved_permissions = perms
        else:
            request.state.user = None
            request.state.resolved_permissions = set()
        tenant = request.headers.get("X-Test-Tenant")
        if tenant:
            request.state.tenant_id = tenant
        return await call_next(request)


@dataclass
class FakeUsageOutcome:
    ok: bool = True
    replayed: bool = False
    limit: int = 10
    used: int = 0
    requested: int = 1
    period_end: Any = None


@dataclass
class FakeBillingUsage:
    """In-memory ``app.state.billing_usage`` stub tracking charges and refunds."""

    limit: int = 100
    used: int = 0
    charges: list[dict[str, Any]] = field(default_factory=list)
    refunds: list[dict[str, Any]] = field(default_factory=list)
    seen_keys: dict[str, str] = field(default_factory=dict)

    async def consume(
        self, tenant_id: str, meter: str, qty: int, idempotency_key: str, *, source: str
    ) -> Any:
        if idempotency_key in self.seen_keys:
            state = self.seen_keys[idempotency_key]
            if state == "refunded":
                return FakeUsageOutcome(ok=False)
            return FakeUsageOutcome(ok=True, replayed=True)
        if self.used + qty > self.limit:
            return type(
                "Exceeded",
                (),
                {
                    "ok": False,
                    "limit": self.limit,
                    "used": self.used,
                    "requested": qty,
                    "period_end": None,
                },
            )()
        self.used += qty
        self.seen_keys[idempotency_key] = "charged"
        self.charges.append(
            {"tenant_id": tenant_id, "meter": meter, "qty": qty, "key": idempotency_key}
        )
        return FakeUsageOutcome(ok=True, replayed=False)

    async def refund(self, tenant_id: str, meter: str, idempotency_key: str) -> bool:
        if self.seen_keys.get(idempotency_key) != "charged":
            return False
        self.seen_keys[idempotency_key] = "refunded"
        self.used = max(0, self.used - 1)
        self.refunds.append({"tenant_id": tenant_id, "meter": meter, "key": idempotency_key})
        return True


def parse_sse_events(raw_text: str) -> list[dict[str, Any]]:
    """Parse ``data: {...}\\n\\n`` SSE frames into JSON dicts."""
    events: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line.removeprefix("data: ")))
    return events


def user_headers(
    user: str = "u1",
    *,
    tenant: str = "t1",
    roles: str = "",
    perms: str = "",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    headers = {"X-Test-User": user, "X-Test-Tenant": tenant}
    if roles:
        headers["X-Test-Roles"] = roles
    if perms:
        headers["X-Test-Perms"] = perms
    if extra:
        headers.update(extra)
    return headers


@asynccontextmanager
async def agent_api_app(
    *,
    multi_tenant: bool = True,
    billing_usage: FakeBillingUsage | None = None,
    ai_settings: AiSettings | None = None,
    database_url: str = "sqlite+aiosqlite:///:memory:",
) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    """Build an isolated FastAPI app + HTTPX client backed by SQLite."""
    # Ensure tables are imported before create_all.
    from sm_ai.models import thread as _thread_models  # noqa: F401

    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    class _TestSession(Session):
        pass

    tenancy.install_guard(_TestSession)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, sync_session_class=_TestSession, expire_on_commit=False
    )

    ai_services = services.install(services.AiServices(settings=ai_settings or AiSettings()))
    ai_services.tenancy = TenancyMode.MULTI if multi_tenant else TenancyMode.SINGLE
    app = FastAPI()
    app.state.sm = SimpleNamespace(db=SimpleNamespace(session_factory=session_factory))
    app.state.sm_ai = ai_services
    if billing_usage is not None:
        app.state.billing_usage = billing_usage

    app.add_middleware(HeaderAuthMiddleware)

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    prefixed = APIRouter(prefix=constants.ROUTE_PREFIX_API)
    prefixed.include_router(agents_router)
    prefixed.include_router(threads_router)
    app.include_router(prefixed)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield app, client
    finally:
        services.reset()
        await engine.dispose()
