from unittest.mock import AsyncMock

import pytest
from sm_realtime.core.constants import HEADER_STREAM
from sm_realtime.web.origin import OriginStreamMiddleware, current_origin_stream


@pytest.mark.parametrize(
    "values,expected",
    [
        ([b"a" * 32], "a" * 32),
        ([b"A" * 32], None),
        ([b"a" * 31], None),
        ([b"\xff"], None),
        ([b"a" * 32, b"b" * 32], None),
        ([], None),
    ],
)
async def test_origin_middleware_rejects_malformed_header(values, expected):
    async def app(scope, receive, send):
        assert current_origin_stream.get() == expected

    token = current_origin_stream.set("outer")
    try:
        await OriginStreamMiddleware(app)(
            {
                "type": "http",
                "headers": [(HEADER_STREAM.lower().encode(), value) for value in values],
            },
            AsyncMock(),
            AsyncMock(),
        )
        assert current_origin_stream.get() == "outer"
    finally:
        current_origin_stream.reset(token)
