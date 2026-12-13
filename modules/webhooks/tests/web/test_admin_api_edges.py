"""Edge-case admin API tests: breaker preservation, active redelivery conflict, limits."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from simple_module_core.runtime.datetimes import utcnow
from simple_module_db import finalize_session
from sm_webhooks.core import constants, tenancy
from sm_webhooks.models import WebhookDelivery, WebhookEndpoint

from tests.web.test_admin_api import _build_app, _client, _public_dns


@pytest.mark.unbound_tenant
async def test_breaker_preservation_and_active_redeliver_conflict(db_state):
    app = _build_app(
        db_state,
        permissions={constants.PERM_VIEW, constants.PERM_MANAGE},
        with_session=True,
    )
    now = utcnow()
    with tenancy.tenant_scope("default"):
        async with db_state.session_factory() as s:
            ep = WebhookEndpoint(
                name="Flaky EP",
                url="https://hooks.example.com/flaky",
                events=["webhooks.test"],
                signing_secret="enc:v2:dummy",
                enabled=True,
                consecutive_failures=7,
                created_at=now,
                updated_at=now,
            )
            s.add(ep)
            await s.flush()
            active = WebhookDelivery(
                endpoint_id=ep.id,
                event_name="webhooks.test",
                event_id="evt-delivering",
                payload={"ok": True},
                status=constants.STATUS_DELIVERING,
                attempts=1,
                next_attempt_at=now,
                created_at=now,
            )
            s.add(active)
            await finalize_session(s)
            ep_id, active_id = str(ep.id), str(active.id)

    with patch("sm_webhooks.delivery.url_safety._default_resolver", _public_dns):
        async with _client(app) as client:
            csrf = {"X-CSRF-Token": (await client.get("/csrf-token")).json()["token"]}
            # Editing name while enabled=True must NOT reset consecutive_failures.
            patched = await client.patch(
                f"/api/webhooks/endpoints/{ep_id}",
                json={"name": "Flaky EP Renamed", "enabled": True},
                headers=csrf,
            )
            assert patched.status_code == 200
            assert patched.json()["consecutive_failures"] == 7

            # Disabling and re-enabling resets consecutive_failures.
            disabled = await client.patch(
                f"/api/webhooks/endpoints/{ep_id}",
                json={"enabled": False},
                headers=csrf,
            )
            assert disabled.status_code == 200
            reenabled = await client.patch(
                f"/api/webhooks/endpoints/{ep_id}",
                json={"enabled": True},
                headers=csrf,
            )
            assert reenabled.status_code == 200
            assert reenabled.json()["consecutive_failures"] == 0

            # Actively delivering row cannot be manually redelivered (409).
            conflict = await client.post(
                f"/api/webhooks/deliveries/{active_id}/redeliver", headers=csrf
            )
            assert conflict.status_code == 409

            # Rotating an unreadable stored secret discards previous_signing_secret.
            rotated = await client.post(
                f"/api/webhooks/endpoints/{ep_id}/rotate-secret", headers=csrf
            )
            assert rotated.status_code == 200
            assert rotated.json()["signing_secret"].startswith(constants.SECRET_PREFIX)
            assert rotated.json()["previous_secret_expires_at"] is None
