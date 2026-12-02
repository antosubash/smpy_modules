"""Unit tests for AI usage logging, summary queries, and retention cleanup."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sm_ai.core import services
from sm_ai.core.tenancy import tenant_scope
from sm_ai.models import AiUsageEvent
from sm_ai.usage import (
    purge_expired_usage,
    purge_expired_usage_all_tenants,
    query_usage_summary,
    record_usage,
)
from sqlmodel import select


def _ev(
    tenant_id: str,
    source: str,
    created_at: datetime,
    *,
    tier: str = "chat",
    model: str = "claude-opus-5",
    in_tok: int = 0,
    out_tok: int = 0,
    ms: int = 0,
    outcome: str = "ok",
) -> AiUsageEvent:
    return AiUsageEvent(
        tenant_id=tenant_id,
        billing_subject=tenant_id,
        source=source,
        tier=tier,
        model_name=model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        latency_ms=ms,
        outcome=outcome,
        created_at=created_at,
    )


async def test_record_usage_skips_when_no_session_factory():
    services.reset()
    assert await record_usage(source="test:noop", model_name="m") is False


async def test_record_usage_never_raises_on_db_error():
    def broken_factory():
        raise RuntimeError("db unavailable")

    ok = await record_usage(
        source="test:broken",
        model_name="m",
        tenant_id="default",
        session_factory=broken_factory,
    )
    assert ok is False


async def test_record_and_query_usage_summary_tenant_scoped_and_cross_tenant(usage_db):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    d = timedelta
    async with usage_db() as session:
        with tenant_scope("acme"):
            session.add_all(
                [
                    _ev(
                        "acme",
                        "images:classify",
                        now - d(days=1),
                        tier="vision",
                        model="gpt-4o",
                        in_tok=100,
                        out_tok=20,
                        ms=400,
                    ),
                    _ev(
                        "acme",
                        "agent:helper",
                        now - d(days=2),
                        in_tok=300,
                        out_tok=150,
                        ms=800,
                        outcome="ai_error",
                    ),
                    _ev("acme", "agent:helper", now - d(days=45), in_tok=500, out_tok=200, ms=600),
                ]
            )
            await session.commit()
        with tenant_scope("other"):
            session.add(
                _ev(
                    "other",
                    "images:classify",
                    now - d(days=1),
                    tier="vision",
                    model="gpt-4o",
                    in_tok=50,
                    out_tok=10,
                    ms=200,
                )
            )
            await session.commit()

    async with usage_db() as session:
        with tenant_scope("acme"):
            summary = await query_usage_summary(session, days=30, now=now)
        assert summary.days == 30
        assert summary.calls == 2
        assert summary.input_tokens == 400
        assert summary.output_tokens == 170
        assert summary.error_calls == 1
        assert summary.avg_latency_ms == 600
        assert {b.source for b in summary.by_source} == {"images:classify", "agent:helper"}
        assert {(b.model_name, b.tier) for b in summary.by_model} == {
            ("gpt-4o", "vision"),
            ("claude-opus-5", "chat"),
        }
        assert [b.tenant_id for b in summary.by_tenant] == ["acme"]
        assert [b.day for b in summary.by_day] == ["2026-12-01", "2026-11-30"]

        cross = await query_usage_summary(session, days=30, cross_tenant=True, now=now)
        assert cross.calls == 3
        assert {b.tenant_id for b in cross.by_tenant} == {"acme", "other"}


async def test_purge_expired_usage_and_all_tenants(usage_db):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    async with usage_db() as session:
        with tenant_scope("acme"):
            session.add_all(
                [
                    _ev("acme", "old", now - timedelta(days=100)),
                    _ev("acme", "fresh", now - timedelta(days=5)),
                ]
            )
            await session.commit()

    async with usage_db() as session:
        with tenant_scope("acme"):
            assert await purge_expired_usage(session, older_than_days=0, now=now) == 0

    result = await purge_expired_usage_all_tenants(usage_db, older_than_days=90, now=now)
    assert result == {"tenants": 1, "deleted": 1}

    async with usage_db() as session:
        with tenant_scope("acme"):
            remaining = (await session.execute(select(AiUsageEvent))).scalars().all()
            assert [r.source for r in remaining] == ["fresh"]
