"""Aggregated read queries over ``ai_usage_events``."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from simple_module_db import no_tenant
from sqlalchemy import case, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import SQLModel, col, select

from sm_ai.core.tenancy import all_tenants
from sm_ai.models.thread import utcnow
from sm_ai.models.usage import AiUsageEvent

NON_ERROR_OUTCOMES: frozenset[str] = frozenset({"ok", "awaiting_approval"})


class UsageTotals(SQLModel):
    """Aggregate counters shared by the summary and every breakdown row."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error_calls: int = 0
    avg_latency_ms: int = 0


class UsageSourceBucket(UsageTotals):
    source: str


class UsageModelBucket(UsageTotals):
    model_name: str
    tier: str


class UsageTenantBucket(UsageTotals):
    tenant_id: str


class UsageDayBucket(UsageTotals):
    day: str


class UsageSummaryOut(UsageTotals):
    """Admin usage report for the trailing ``days`` window."""

    days: int
    by_source: list[UsageSourceBucket] = []
    by_model: list[UsageModelBucket] = []
    by_tenant: list[UsageTenantBucket] = []
    by_day: list[UsageDayBucket] = []


def _error_expr() -> Any:
    return func.coalesce(
        func.sum(case((col(AiUsageEvent.outcome).notin_(NON_ERROR_OUTCOMES), 1), else_=0)),
        0,
    )


def _metric_columns() -> tuple[Any, ...]:
    return (
        func.count(col(AiUsageEvent.id)).label("calls"),
        func.coalesce(func.sum(col(AiUsageEvent.input_tokens)), 0).label("input_tokens"),
        func.coalesce(func.sum(col(AiUsageEvent.output_tokens)), 0).label("output_tokens"),
        _error_expr().label("error_calls"),
        func.coalesce(func.avg(col(AiUsageEvent.latency_ms)), 0).label("avg_latency_ms"),
    )


def _row_metrics(row: Any) -> dict[str, int]:
    return {
        "calls": int(row.calls or 0),
        "input_tokens": int(row.input_tokens or 0),
        "output_tokens": int(row.output_tokens or 0),
        "error_calls": int(row.error_calls or 0),
        "avg_latency_ms": round(float(row.avg_latency_ms or 0)),
    }


def _maybe_all_tenants(stmt: Any, cross_tenant: bool) -> Any:
    return all_tenants(stmt).execution_options(all_tenants=True) if cross_tenant else stmt


async def _run_summary_queries(
    session: AsyncSession,
    *,
    days: int,
    cutoff: datetime,
    cross_tenant: bool,
) -> UsageSummaryOut:
    metrics = _metric_columns()
    where_clause = col(AiUsageEvent.created_at) >= cutoff

    totals_stmt = _maybe_all_tenants(select(*metrics).where(where_clause), cross_tenant)
    totals_row = (await session.execute(totals_stmt)).one()

    source_stmt = _maybe_all_tenants(
        select(col(AiUsageEvent.source).label("source"), *metrics)
        .where(where_clause)
        .group_by(col(AiUsageEvent.source))
        .order_by(func.count(col(AiUsageEvent.id)).desc(), col(AiUsageEvent.source)),
        cross_tenant,
    )
    source_rows = (await session.execute(source_stmt)).all()

    model_stmt = _maybe_all_tenants(
        select(
            col(AiUsageEvent.model_name).label("model_name"),
            col(AiUsageEvent.tier).label("tier"),
            *metrics,
        )
        .where(where_clause)
        .group_by(col(AiUsageEvent.model_name), col(AiUsageEvent.tier))
        .order_by(func.count(col(AiUsageEvent.id)).desc(), col(AiUsageEvent.model_name)),
        cross_tenant,
    )
    model_rows = (await session.execute(model_stmt)).all()

    tenant_stmt = _maybe_all_tenants(
        select(col(AiUsageEvent.tenant_id).label("tenant_id"), *metrics)
        .where(where_clause)
        .group_by(col(AiUsageEvent.tenant_id))
        .order_by(func.count(col(AiUsageEvent.id)).desc(), col(AiUsageEvent.tenant_id)),
        cross_tenant,
    )
    tenant_rows = (await session.execute(tenant_stmt)).all()

    day_col = func.date(col(AiUsageEvent.created_at))
    day_stmt = _maybe_all_tenants(
        select(day_col.label("day"), *metrics)
        .where(where_clause)
        .group_by(day_col)
        .order_by(day_col.desc()),
        cross_tenant,
    )
    day_rows = (await session.execute(day_stmt)).all()

    return UsageSummaryOut(
        days=days,
        **_row_metrics(totals_row),
        by_source=[
            UsageSourceBucket(source=str(r.source or ""), **_row_metrics(r)) for r in source_rows
        ],
        by_model=[
            UsageModelBucket(
                model_name=str(r.model_name or ""),
                tier=str(r.tier or ""),
                **_row_metrics(r),
            )
            for r in model_rows
        ],
        by_tenant=[
            UsageTenantBucket(tenant_id=str(r.tenant_id or ""), **_row_metrics(r))
            for r in tenant_rows
        ],
        by_day=[UsageDayBucket(day=str(r.day), **_row_metrics(r)) for r in day_rows],
    )


async def query_usage_summary(
    session: AsyncSession,
    *,
    days: int = 30,
    cross_tenant: bool = False,
    now: datetime | None = None,
) -> UsageSummaryOut:
    """Aggregate usage events over the trailing ``days`` window.

    Runs inside the currently bound tenant by default (enforced by the fail-closed
    ORM guard). Pass ``cross_tenant=True`` for deliberate platform-wide reports.
    """
    eff_days = max(1, int(days))
    cutoff = (now or utcnow()) - timedelta(days=eff_days)
    if cross_tenant:
        with no_tenant():
            return await _run_summary_queries(
                session, days=eff_days, cutoff=cutoff, cross_tenant=True
            )
    return await _run_summary_queries(session, days=eff_days, cutoff=cutoff, cross_tenant=False)
