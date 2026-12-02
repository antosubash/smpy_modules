"""Tests for Pydantic AI message serialization and binary image stripping."""

from __future__ import annotations

import base64
import hashlib
import json

from pydantic_ai.messages import (
    BinaryContent,
    ImageUrl,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from sm_ai.threads.serialization import (
    IMAGE_OMITTED_KIND,
    deserialize_messages,
    serialize_messages,
)


def test_roundtrip_text_and_tool_messages():
    messages = [
        ModelRequest(parts=[UserPromptPart(content="Check parcel 42")]),
        ModelResponse(
            parts=[
                TextPart(content="Inspecting parcel 42."),
                ToolCallPart(tool_name="get_parcel", args={"id": 42}, tool_call_id="tc_1"),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="get_parcel",
                    content={"status": "ok", "area_ha": 12.5},
                    tool_call_id="tc_1",
                )
            ]
        ),
    ]

    payloads = serialize_messages(messages)
    assert len(payloads) == 3

    restored = deserialize_messages(payloads)
    assert len(restored) == 3
    assert isinstance(restored[0], ModelRequest)
    assert isinstance(restored[1], ModelResponse)
    assert isinstance(restored[2], ModelRequest)
    assert restored[0].parts[0].content == "Check parcel 42"
    assert restored[1].parts[1].tool_name == "get_parcel"
    assert restored[2].parts[0].content == {"status": "ok", "area_ha": 12.5}


def test_binary_image_stripped_on_serialize_and_replaced_on_deserialize():
    raw_bytes = b"\x89PNG\r\n\x1a\nfake-satellite-tile-bytes"
    expected_sha = hashlib.sha256(raw_bytes).hexdigest()
    b64_bytes = base64.b64encode(raw_bytes).decode("ascii")

    msg = ModelRequest(
        parts=[
            UserPromptPart(
                content=[
                    "Describe this tile",
                    BinaryContent(data=raw_bytes, media_type="image/png", identifier="tile-99"),
                ]
            )
        ]
    )

    payloads = serialize_messages([msg])
    serialized_json = json.dumps(payloads)
    assert b64_bytes not in serialized_json

    descriptor = payloads[0]["parts"][0]["content"][1]
    assert descriptor == {
        "kind": IMAGE_OMITTED_KIND,
        "media_type": "image/png",
        "sha256": expected_sha,
        "size_bytes": len(raw_bytes),
        "ref": "tile-99",
    }

    restored = deserialize_messages(payloads)
    assert len(restored) == 1
    parts = restored[0].parts[0].content
    assert parts[0] == "Describe this tile"
    assert isinstance(parts[1], str)
    assert "image omitted" in parts[1]
    assert "tile-99" in parts[1]


def test_data_uri_image_url_and_tool_return_binary_are_stripped():
    raw_webp = b"RIFFxxxxWEBPfake"
    b64_webp = base64.b64encode(raw_webp).decode("ascii")
    raw_jpg = b"\xff\xd8\xff\xe0fake-jpeg"
    b64_jpg = base64.b64encode(raw_jpg).decode("ascii")

    msg = ModelRequest(
        parts=[
            ToolReturnPart(
                tool_name="fetch_tile",
                content=[BinaryContent(data=raw_webp, media_type="image/webp")],
                tool_call_id="c1",
            ),
            ToolReturnPart(
                tool_name="fetch_preview",
                content=ImageUrl(url=f"data:image/jpeg;base64,{b64_jpg}"),
                tool_call_id="c2",
            ),
        ]
    )

    payloads = serialize_messages([msg])
    dumped = json.dumps(payloads)
    assert b64_webp not in dumped
    assert b64_jpg not in dumped

    assert payloads[0]["parts"][0]["content"][0]["kind"] == IMAGE_OMITTED_KIND
    assert payloads[0]["parts"][0]["content"][0]["media_type"] == "image/webp"
    assert payloads[0]["parts"][1]["content"]["kind"] == IMAGE_OMITTED_KIND
    assert payloads[0]["parts"][1]["content"]["media_type"] == "image/jpeg"

    restored = deserialize_messages(payloads)
    assert len(restored) == 1
    assert "image omitted" in restored[0].parts[0].content[0]
    assert "image omitted" in restored[0].parts[1].content


def test_empty_sequences():
    assert serialize_messages([]) == []
    assert deserialize_messages([]) == []
