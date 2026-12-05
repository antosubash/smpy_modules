"""Step state is JSON only: what ``dump_json`` accepts, and what it refuses."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sm_workflows.contracts import WorkflowError, dump_json, load_json


class Item(BaseModel):
    sku: str
    at: datetime
    qty: int = 1


def test_model_with_datetime_round_trips():
    item = Item(sku="a-1", at=datetime(2026, 12, 4, 10, 30, tzinfo=UTC))
    dumped = dump_json(item)
    assert dumped == {"sku": "a-1", "at": "2026-12-04T10:30:00Z", "qty": 1}
    json.dumps(dumped)  # really JSON
    assert load_json(dumped, Item) == item


def test_datetime_and_containers():
    at = datetime(2026, 1, 2, tzinfo=UTC)
    dumped = dump_json({"when": at, "items": [1, "two", None, True], "n": Decimal("1.5")})
    json.dumps(dumped)
    assert load_json(dumped["when"], datetime) == at
    assert dumped["items"] == [1, "two", None, True]


def test_load_without_model_returns_the_document():
    assert load_json({"a": [1]}, None) == {"a": [1]}


def test_primitives_and_none():
    for value in (None, 0, 1.5, "x", True, [], {}):
        assert dump_json(value) == value


def test_arbitrary_object_is_refused():
    with pytest.raises(WorkflowError, match="unserializable"):
        dump_json(object())
    with pytest.raises(WorkflowError, match="unserializable"):
        dump_json({"nested": [object()]})
