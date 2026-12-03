"""Regression tests for Puck draft prose extraction in pagebuilder AI SEO (#392)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sm_ai.contracts import AiCallResult


@pytest.mark.asyncio
async def test_columns_block_nested_content_is_extracted(authed_client, monkeypatch):
    mock_call = AsyncMock(
        return_value=AiCallResult(output="Renewable Heating Overview", model_name="fast-1")
    )
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    draft_with_columns = {
        "content": [
            {
                "type": "Columns",
                "props": {
                    "id": "Columns-12345678-1234-1234-1234-1234567890ab",
                    "gap": "lg",
                    "columns": [
                        {
                            "span": 6,
                            "content": [
                                {
                                    "type": "Text",
                                    "props": {
                                        "id": "Text-12345678-1234-1234-1234-1234567890ab",
                                        "text": "District heating cuts municipal emissions by 40%.",
                                    },
                                }
                            ],
                        },
                        {
                            "span": 6,
                            "content": [
                                {
                                    "type": "Grid",
                                    "props": {
                                        "columns": "2",
                                        "gap": "md",
                                        "grid": [
                                            {
                                                "type": "Heading",
                                                "props": {"title": "Vienna Pilot Results"},
                                            }
                                        ],
                                    },
                                }
                            ],
                        },
                    ],
                },
            }
        ],
        "root": {"props": {}},
    }

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_title", "draft_data": draft_with_columns},
    )
    assert res.status_code == 200
    assert res.json()["suggestion"] == "Renewable Heating Overview"
    prompt = mock_call.await_args.args[0]
    assert "District heating cuts municipal emissions by 40%." in prompt
    assert "Vienna Pilot Results" in prompt


@pytest.mark.asyncio
async def test_layout_only_draft_rejected_with_422_before_ai_call(authed_client, monkeypatch):
    mock_call = AsyncMock()
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    layout_only_draft = {
        "content": [
            {
                "type": "Grid",
                "props": {
                    "id": "Grid-12345678-1234-1234-1234-1234567890ab",
                    "columns": "3",
                    "gap": "md",
                    "grid": [],
                },
            },
            {
                "type": "Columns",
                "props": {
                    "id": "Columns-12345678-1234-1234-1234-1234567890ab",
                    "gap": "lg",
                    "columns": [{"content": []}, {"content": []}],
                },
            },
            {
                "type": "Container",
                "props": {
                    "align": "center",
                    "variant": "muted",
                    "size": "lg",
                    "container": [],
                },
            },
        ],
        "root": {"props": {}},
    }

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={"field": "meta_description", "draft_data": layout_only_draft},
    )
    assert res.status_code == 422
    mock_call.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("block_type", "props", "expected_prose"),
    [
        (
            "Alert",
            {"title": "", "message": "Scheduled maintenance starts at 22:00 UTC."},
            "Scheduled maintenance starts at 22:00 UTC.",
        ),
        (
            "FeatureGrid",
            {"columns": "3", "subtext": "Built for multi-tenant editorial teams."},
            "Built for multi-tenant editorial teams.",
        ),
        (
            "Steps",
            {"intro": "Follow these three steps to publish your first site."},
            "Follow these three steps to publish your first site.",
        ),
    ],
)
async def test_builtin_prose_fields_extracted(
    authed_client, monkeypatch, block_type, props, expected_prose
):
    mock_call = AsyncMock(return_value=AiCallResult(output="Suggested copy", model_name="fast-1"))
    monkeypatch.setattr("sm_ai.contracts.call", mock_call)

    res = await authed_client.post(
        "/api/pagebuilder/pages/suggest-seo",
        json={
            "field": "meta_description",
            "draft_data": {
                "content": [{"type": block_type, "props": props}],
                "root": {"props": {}},
            },
        },
    )
    assert res.status_code == 200
    assert expected_prose in mock_call.await_args.args[0]
