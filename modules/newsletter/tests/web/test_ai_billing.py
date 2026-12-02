"""Billing metering charge/refund regression tests for ``/api/newsletter/ai/*``."""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sm_ai.contracts import AiCallError, AiCallResult
from sm_newsletter.ai import client as ai_client
from sm_newsletter.core import constants
from sm_newsletter.web.endpoints import ai_api

from tests.support.app import build_app
from tests.support.news_seed import seed_article

API = constants.ROUTE_PREFIX_API
SUGGEST = f"{API}/ai/suggest-subject"
DRAFT = f"{API}/ai/draft-from-articles"
EDIT = {"x-perms": f"{constants.PERM_VIEW},{constants.PERM_EDIT}"}

SAMPLE_BODY = [{"type": "Heading", "props": {"id": "h1", "text": "Update", "level": "1"}}]


class _BillingSpy:
    """Mimics ``RequiresQuota`` / ``RequiresAiRequest``: charges before yield, refunds on raise."""

    def __init__(self) -> None:
        self.charged = 0
        self.refunded = 0
        self.seen_charges: list[Any] = []

    def dependency(self) -> Any:
        async def _dep() -> AsyncIterator[dict[str, Any]]:
            self.charged += 1
            charge = {"id": self.charged, "subject": "default"}
            try:
                yield charge
            except BaseException:
                self.refunded += 1
                raise

        return Depends(_dep)


@asynccontextmanager
async def _metered_app(monkeypatch: pytest.MonkeyPatch, call_handler: Any):
    spy = _BillingSpy()
    contracts = SimpleNamespace(
        call=call_handler,
        AiCallError=AiCallError,
        RequiresAiRequest=spy.dependency,
    )
    orig_loader = ai_client._load_contracts
    monkeypatch.setattr(ai_client, "_load_contracts", lambda: contracts)
    importlib.reload(ai_api)
    app, state = await build_app()
    try:
        yield app, state, spy
    finally:
        await state.engine.dispose()
        monkeypatch.setattr(ai_client, "_load_contracts", orig_loader)
        importlib.reload(ai_api)


async def test_billing_charges_once_on_success_without_refund(monkeypatch):
    async def ok_call(instruction: str, output_type: type[Any], **kwargs: Any):
        spy.seen_charges.append(kwargs["request_charge"])
        if "heading" in output_type.model_fields:
            out = output_type(
                subject="Digest", preheader="Preview", heading="Highlights", intro="Hello."
            )
        else:
            out = output_type(subject="Subject", preheader="Preheader")
        return AiCallResult(output=out, model_name="fast-1")

    async with _metered_app(monkeypatch, ok_call) as (app, state, spy):
        app.state.news = SimpleNamespace()
        aid = await seed_article(state, "default", title="Story", slug="story")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r1 = await c.post(SUGGEST, json={"body": SAMPLE_BODY}, headers=EDIT)
            assert r1.status_code == 200
            r2 = await c.post(DRAFT, json={"article_ids": [aid]}, headers=EDIT)
            assert r2.status_code == 200
        assert (spy.charged, spy.refunded) == (2, 0)
        assert [c["id"] for c in spy.seen_charges] == [1, 2]


@pytest.mark.parametrize(
    ("path", "payload", "mount_news", "ai_error", "expected_status"),
    [
        (SUGGEST, {"body": []}, False, None, 422),
        (DRAFT, {"article_ids": [1]}, False, None, 409),
        (DRAFT, {"article_ids": [999999]}, True, None, 404),
        (SUGGEST, {"body": SAMPLE_BODY}, False, "ai_error", 502),
        (SUGGEST, {"body": SAMPLE_BODY}, False, "ai_not_configured", 503),
    ],
)
async def test_billing_refunds_on_validation_and_provider_failures(
    monkeypatch, path, payload, mount_news, ai_error, expected_status
):
    async def fail_call(*args: Any, **kwargs: Any):
        if ai_error is not None:
            raise AiCallError(ai_error)
        raise AssertionError("call() should not run on pre-validation failure")

    async with _metered_app(monkeypatch, fail_call) as (app, _state, spy):
        if mount_news:
            app.state.news = SimpleNamespace()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            res = await c.post(path, json=payload, headers=EDIT)
            assert res.status_code == expected_status
        assert spy.charged == 1
        assert spy.refunded == 1
