"""Tests for sealed secrets, rotation, tenant teardown, and retention pruning."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.core import constants, crypto, retention, sealed_secret, teardown, tenancy
from sm_webhooks.core.errors import WebhooksKeyUnreadableError
from sm_webhooks.core.settings import WebhooksSettings
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint
from sqlalchemy import select


def test_sealed_secret_roundtrip_and_idempotency():
    raw = sealed_secret.generate_signing_secret()
    assert raw.startswith(constants.SECRET_PREFIX)
    sealed = sealed_secret.seal_secret(raw)
    assert crypto.is_encrypted(sealed)
    assert sealed.startswith("enc:v2:")
    # Sealing an already-sealed value is a no-op.
    assert sealed_secret.seal_secret(sealed) == sealed
    assert sealed_secret.unseal_secret(sealed) == raw


def test_unreadable_secret_raises_domain_error():
    bad = "enc:v99:not-valid"
    with pytest.raises(WebhooksKeyUnreadableError):
        sealed_secret.unseal_secret(bad)


@pytest.mark.unbound_tenant
async def test_teardown_deletes_only_target_tenant(db_state):
    now = utcnow()
    for tid in ("tenant-a", "tenant-b"):
        with tenancy.tenant_scope(tid):
            async with db_state.session_factory() as s:
                ep = WebhookEndpoint(
                    name=f"EP {tid}",
                    url="https://hooks.example.com/a",
                    events=["webhooks.test"],
                    signing_secret=sealed_secret.seal_secret("whsec_abc"),
                    created_at=now,
                    updated_at=now,
                )
                s.add(ep)
                await s.flush()
                s.add(
                    WebhookDelivery(
                        endpoint_id=ep.id,
                        event_name="webhooks.test",
                        event_id="evt-1",
                        payload={"ok": True},
                        next_attempt_at=now,
                        created_at=now,
                    )
                )
                await finalize_session(s)

    removed = await teardown.on_tenant_deleted(
        SimpleNamespace(tenant_id="tenant-a"), factory=db_state.session_factory
    )
    assert removed == 2

    with tenancy.tenant_scope("tenant-a"):
        async with db_state.session_factory() as s:
            assert (await s.execute(select(WebhookEndpoint))).scalars().all() == []
            assert (await s.execute(select(WebhookDelivery))).scalars().all() == []

    with tenancy.tenant_scope("tenant-b"):
        async with db_state.session_factory() as s:
            assert len((await s.execute(select(WebhookEndpoint))).scalars().all()) == 1
            assert len((await s.execute(select(WebhookDelivery))).scalars().all()) == 1


@pytest.mark.unbound_tenant
async def test_retention_prunes_only_expired_deliveries(db_state):
    now = utcnow()
    old = now - timedelta(days=45)
    recent = now - timedelta(days=5)

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="EP",
                url="https://hooks.example.com/a",
                events=["webhooks.test"],
                signing_secret=sealed_secret.seal_secret("whsec_abc"),
                created_at=old,
                updated_at=old,
            )
            s.add(ep)
            await s.flush()
            for eid, status, ts in (
                ("old-delivered", constants.STATUS_DELIVERED, old),
                ("old-dead", constants.STATUS_DEAD, old),
                ("old-pending", constants.STATUS_PENDING, old),
                ("old-failed", constants.STATUS_FAILED, old),
                ("recent-delivered", constants.STATUS_DELIVERED, recent),
            ):
                s.add(
                    WebhookDelivery(
                        endpoint_id=ep.id,
                        event_name="webhooks.test",
                        event_id=eid,
                        payload={},
                        status=status,
                        next_attempt_at=ts,
                        created_at=ts,
                    )
                )
            await finalize_session(s)

    deleted = await retention.prune_due(
        db_state.session_factory,
        settings=WebhooksSettings(retention_days=30),
        now=now,
    )
    assert deleted == 2

    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            remaining = {d.event_id for d in (await s.execute(select(WebhookDelivery))).scalars()}
            assert remaining == {"old-pending", "old-failed", "recent-delivered"}
