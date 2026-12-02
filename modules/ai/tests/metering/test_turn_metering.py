"""Regression tests for turn metering key/source limits and billing outcomes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sm_ai.core import constants
from sm_ai.metering.turns import TurnMeteringError, _idempotency_key, _source, charge_turn
from sm_billing.contracts.metering import Exceeded, Refunded
from sm_billing.metering.validate import check_call


def _fake_request(
    *,
    key: str | None = None,
    path: str = "/api/ai/threads/t1/messages",
    usage: Any = None,
) -> Any:
    headers = {constants.IDEMPOTENCY_HEADER: key} if key is not None else {}
    return SimpleNamespace(
        headers=headers,
        scope={"route": SimpleNamespace(path=path)},
        url=SimpleNamespace(path=path),
        app=SimpleNamespace(state=SimpleNamespace(**{constants.BILLING_USAGE_ATTR: usage})),
    )


def test_idempotency_key_and_source_boundaries_match_billing_validator() -> None:
    # 121-char key is accepted and passes billing's real check_call validator.
    k121 = "k" * 121
    assert _idempotency_key(_fake_request(key=k121)) == k121
    src = _source(_fake_request(path="/" + "x" * 90))
    assert len(src) == 64
    check_call("tenant-1", constants.METER_REQUESTS, 1, k121, src)

    # 122-char key is rejected with 400 invalid_idempotency_key.
    with pytest.raises(TurnMeteringError) as exc_info:
        _idempotency_key(_fake_request(key="k" * 122))
    assert exc_info.value.status_code == 400
    assert exc_info.value.body == {"detail": "invalid_idempotency_key"}


@pytest.mark.anyio
async def test_real_refunded_outcome_returns_409_and_exceeded_returns_402() -> None:
    class _StubUsage:
        def __init__(self, outcome: Any) -> None:
            self._outcome = outcome

        async def consume(
            self, _subject: str, _meter: str, _qty: int, _key: str, *, source: str
        ) -> Any:
            assert len(source) <= 64
            return self._outcome

    # Real sm_billing Refunded carries `.limit` and must map to 409 idempotency_key_spent.
    refunded_usage = _StubUsage(Refunded(used=1, limit=10, period_end=None))
    req_ref = _fake_request(key="k-spent", usage=refunded_usage)
    with pytest.raises(TurnMeteringError) as ref_err:
        await charge_turn(req_ref, tenant_id="t1")
    assert ref_err.value.status_code == 409
    assert ref_err.value.body == {"detail": "idempotency_key_spent"}

    # Real sm_billing Exceeded maps to 402 quota_exceeded.
    exceeded_usage = _StubUsage(Exceeded(used=10, limit=10, requested=1, period_end=None))
    req_exc = _fake_request(key="k-limit", usage=exceeded_usage)
    with pytest.raises(TurnMeteringError) as lim_err:
        await charge_turn(req_exc, tenant_id="t1")
    assert lim_err.value.status_code == 402
    assert lim_err.value.body["detail"] == "quota_exceeded"
