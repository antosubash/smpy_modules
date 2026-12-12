"""check_link: relative paths and same-origin URLs only, never a secret in the query."""

from __future__ import annotations

import pytest
from sm_notifications.core.links import check_link

ORIGIN = "https://app.example"


@pytest.mark.parametrize(
    "link",
    [
        "/notifications",
        "/a?b=1",
        "https://app.example/x",
        "/a#section",
        "/a#tab=2",
        "/" + "a" * 1999,
    ],
)
def test_accepts(link):
    assert check_link(link, ORIGIN) == link


@pytest.mark.parametrize(
    "link",
    [
        "//evil.com",
        "/\\evil.com",
        "javascript:alert(1)",
        "https://other.example/",
        "/a?token=x",
        "/a?T=x",
        "/a?b=1&Sig=x",
        "/" + "a" * 2000,
        "",
        "relative/path",
        "/a\nb",
        "/a#token=x",
        "/a#b=1&Sig=x",
        "https://app.example/x#code=y",
    ],
)
def test_refuses(link):
    with pytest.raises(ValueError):
        check_link(link, ORIGIN)


def test_absolute_needs_an_origin():
    with pytest.raises(ValueError):
        check_link("https://app.example/x", "")
