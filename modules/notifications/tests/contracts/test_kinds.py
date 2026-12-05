from __future__ import annotations

import pytest
from sm_notifications.contracts import kinds
from sm_notifications.contracts.kinds import NotificationKind, all_kinds, get_kind, register_kind


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(kinds, "_REGISTRY", {})


def test_register_and_get():
    k = NotificationKind("a.b", "a.b.label")
    register_kind(k)
    assert get_kind("a.b") is k
    assert k.default_channels == frozenset({"in_app", "email"})
    assert k.digestible is True
    assert all_kinds() == [k]


def test_equal_reregister_is_noop_and_differing_raises():
    register_kind(NotificationKind("a.b", "l"))
    register_kind(NotificationKind("a.b", "l"))
    assert len(all_kinds()) == 1
    with pytest.raises(ValueError):
        register_kind(NotificationKind("a.b", "other"))


def test_unknown_kind():
    with pytest.raises(KeyError):
        get_kind("nope")
