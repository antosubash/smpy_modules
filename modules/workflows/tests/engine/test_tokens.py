"""Resume tokens: HMAC over the nonce, hashed at rest, stable across replays."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sm_workflows.contracts import Run
from sm_workflows.core import secret
from sm_workflows.core.status import ErrorCode, RunStatus, StepKind
from sm_workflows.engine import AdvanceOutcome, advance_run, tokens
from sm_workflows.models import WorkflowToken
from sqlalchemy import select

from tests.engine.support import Empty, define, insert_run, load, steps


def test_mint_is_deterministic_and_keyed():
    raw = tokens.mint("r1", "approve", "nonce")
    assert raw == tokens.mint("r1", "approve", "nonce")
    assert "=" not in raw and len(raw) == 43
    assert raw != tokens.mint("r1", "approve", "other")
    assert raw != tokens.mint("r2", "approve", "nonce")
    assert len(tokens.hash_token(raw)) == 64
    secret.set_secret_provider(lambda: "another-secret")
    assert tokens.mint("r1", "approve", "nonce") != raw


def test_no_secret_refuses(monkeypatch):
    secret.set_secret_provider(None)
    monkeypatch.delenv("SM_SECRET_KEY", raising=False)
    monkeypatch.setattr(secret, "_dotenv_secret", lambda: "")
    monkeypatch.setattr(secret, "_stored_secret", lambda: "")
    with pytest.raises(secret.SecretMissing):
        tokens.mint("r1", "a", "n")


async def test_token_replay_returns_same_raw(sf, clock):
    clock.freeze()
    raws: list[str] = []

    async def flow(run: Run, data: Empty) -> None:
        raws.append(await run.token("approve", ttl=timedelta(days=2), role="admin"))
        await run.sleep("nap", timedelta(minutes=5))

    define("t.token", flow)
    run_id = await insert_run(sf, "t.token")
    assert await advance_run(sf, run_id) is AdvanceOutcome.PROGRESSED
    clock.advance(minutes=6)
    assert await advance_run(sf, run_id) is AdvanceOutcome.COMPLETED

    assert len(raws) == 2 and raws[0] == raws[1]
    async with sf() as db:
        row = (await db.execute(select(WorkflowToken))).scalar_one()
    assert row.token_hash == tokens.hash_token(raws[0])
    assert raws[0] not in (row.nonce, row.token_hash)
    assert (row.name, row.role, row.expires_at) == (
        "approve",
        "admin",
        clock.now - timedelta(minutes=6) + timedelta(days=2),
    )
    (token_step, _nap) = await steps(sf, run_id)
    assert (token_step.name, token_step.kind) == ("token:approve", StepKind.TOKEN)
    assert raws[0] not in str(token_step.output) and row.nonce not in str(token_step.output)


async def test_token_ttl_capped(sf):
    async def capped(run: Run, data: Empty) -> str:
        return await run.token("ok", ttl=timedelta(days=30))

    async def too_long(run: Run, data: Empty) -> str:
        return await run.token("long", ttl=timedelta(days=31))

    define("t.ttl-ok", capped)
    define("t.ttl-long", too_long)
    ok = await insert_run(sf, "t.ttl-ok")
    bad = await insert_run(sf, "t.ttl-long")

    assert await advance_run(sf, ok) is AdvanceOutcome.COMPLETED
    assert await advance_run(sf, bad) is AdvanceOutcome.FAILED
    run = await load(sf, bad)
    assert run.status == RunStatus.FAILED
    assert run.error["code"] == ErrorCode.STEP_FAILED
    assert run.error["message"].startswith("ValueError: token ttl")
    assert await steps(sf, bad) == []
