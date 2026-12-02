"""Unit tests for Keila URL normalisation and KeilaClient API v1 contract."""

from __future__ import annotations

import json

import httpx
import pytest
from sm_newsletter.core.errors import KeilaAuthError, KeilaUnavailable
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.types import KeilaClientError, KeilaHttpUnavailable
from sm_newsletter.keila.urls import normalise_base_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("https://keila.example.org/", "https://keila.example.org"),
        ("HTTPS://keila.example.org/sub///", "https://keila.example.org/sub"),
        ("http://localhost:4000/", "http://localhost:4000"),
    ],
)
def test_normalise_base_url_valid(raw: str, expected: str) -> None:
    assert normalise_base_url(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://keila.example.org",
        "keila.example.org",
        "https://user:pass@keila.example.org",
        "https://keila.example.org?foo=bar",
        "https://keila.example.org#frag",
        "https://keila.example.org?",
        "https://keila.example.org#",
        "https://keila.example.org\r\nX-Injected: 1",
        "https://keila.example.org\x00",
        "https://keila.example.org:0",
        "https://keila.example.org:99999",
        "https://",
        "https://" + "a" * 2050 + ".example.org",
    ],
)
def test_normalise_base_url_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        normalise_base_url(bad)
    assert "pass" not in str(exc_info.value)
    assert "X-Injected" not in str(exc_info.value)


async def test_list_senders_and_segments_and_auth_header() -> None:
    seen_headers: list[httpx.Headers] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_headers.append(req.headers)
        if req.url.path == "/api/v1/senders":
            return httpx.Response(
                200,
                json={
                    "meta": {"count": 1},
                    "data": [
                        {
                            "id": "ms_1",
                            "name": "Main",
                            "from_email": "news@example.org",
                            "from_name": "News",
                            "reply_to_email": "reply@example.org",
                            "reply_to_name": "Reply",
                        }
                    ],
                },
            )
        if req.url.path == "/api/v1/segments":
            return httpx.Response(
                200,
                json={"data": [{"id": "seg_1", "name": "VIP", "filter": {"status": "active"}}]},
            )
        if req.url.path == "/api/v1/segments/seg_1":
            return httpx.Response(
                200, json={"data": {"id": "seg_1", "name": "VIP", "filter": {"status": "active"}}}
            )
        if req.url.path == "/api/v1/segments/missing":
            return httpx.Response(404, json={"errors": [{"status": "404", "title": "Not found"}]})
        raise AssertionError(f"Unexpected request: {req.method} {req.url}")

    async with KeilaClient(
        "https://keila.test/", "secret-key", transport=httpx.MockTransport(handler)
    ) as client:
        senders = await client.list_senders()
        segments = await client.list_segments()
        seg = await client.get_segment("seg_1")
        missing = await client.get_segment("missing")

    assert seen_headers[0]["authorization"] == "Bearer secret-key"
    assert len(senders) == 1 and senders[0].id == "ms_1" and senders[0].reply_to_name == "Reply"
    assert len(segments) == 1 and segments[0].filter == {"status": "active"}
    assert seg is not None and seg.name == "VIP"
    assert missing is None


async def test_contacts_pagination_filter_and_crud() -> None:
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.method == "GET" and req.url.path == "/api/v1/contacts":
            page = int(req.url.params["paginate[page]"])
            if page == 0:
                return httpx.Response(
                    200,
                    json={
                        "meta": {"page": 0, "page_count": 2, "count": 3},
                        "data": [
                            {"id": "c1", "email": "a@example.org", "status": "active"},
                            {"id": "c2", "email": "b@example.org", "status": "active"},
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "meta": {"page": 1, "page_count": 2, "count": 3},
                    "data": [{"id": "c3", "email": "c@example.org", "status": "unsubscribed"}],
                },
            )
        if req.method == "POST" and req.url.path == "/api/v1/contacts":
            body = json.loads(req.content)
            assert body == {"data": {"email": "new@example.org", "first_name": "Ada"}}
            return httpx.Response(
                200,
                json={"data": {"id": "c4", "email": "new@example.org", "first_name": "Ada"}},
            )
        if req.method == "PATCH" and req.url.path == "/api/v1/contacts/c4":
            assert json.loads(req.content) == {"data": {"status": "unsubscribed"}}
            return httpx.Response(
                200,
                json={"data": {"id": "c4", "email": "new@example.org", "status": "unsubscribed"}},
            )
        if req.method == "GET" and req.url.path == "/api/v1/contacts/missing":
            return httpx.Response(404)
        if req.method == "DELETE" and req.url.path == "/api/v1/contacts/c4":
            return httpx.Response(204)
        raise AssertionError(f"Unexpected: {req.method} {req.url}")

    async with KeilaClient(
        "https://keila.test", "k", transport=httpx.MockTransport(handler)
    ) as client:
        all_contacts = [c async for c in client.iter_contacts({"status": "active"}, page_size=2)]
        created = await client.create_contact("new@example.org", first_name="Ada")
        updated = await client.update_contact_status("c4", "unsubscribed")
        assert await client.get_contact("missing") is None
        await client.delete_contact("c4")

    assert [c.id for c in all_contacts] == ["c1", "c2", "c3"]
    assert requests[0].url.params["filter"] == '{"status":"active"}'
    assert requests[0].url.params["paginate[page_size]"] == "2"
    assert created.id == "c4"
    assert updated.status == "unsubscribed"


async def test_send_message_strict_keila_schema() -> None:
    payloads: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/v1/messages"
        payloads.append(json.loads(req.content))
        return httpx.Response(200, json={"data": {"id": "msg_1"}})

    async with KeilaClient(
        "https://keila.test", "k", transport=httpx.MockTransport(handler)
    ) as client:
        res1 = await client.send_message(
            "ms_1", "Hello", "<p>Hi</p>", "Hi", recipient_email="u@example.org"
        )
        res2 = await client.send_message("ms_1", "Plain", "", "Just text", contact_id="c1")
        with pytest.raises(ValueError, match="Exactly one"):
            await client.send_message("ms_1", "Bad", "<p>x</p>", "x")

    assert res1.status_code == 200 and res1.message_id == "msg_1"
    assert payloads[0] == {
        "data": {
            "sender_id": "ms_1",
            "type": "html",
            "subject": "Hello",
            "html_body": "<p>Hi</p>",
            "text_body": "Hi",
            "recipient_email": "u@example.org",
        }
    }
    assert "reply_to" not in payloads[0]["data"]
    assert "headers" not in payloads[0]["data"]
    assert res2.status_code == 200
    assert payloads[1]["data"]["type"] == "text"
    assert payloads[1]["data"]["contact_id"] == "c1"


@pytest.mark.parametrize(
    ("status", "exc_type"),
    [
        (401, KeilaAuthError),
        (403, KeilaAuthError),
        (429, KeilaHttpUnavailable),
        (500, KeilaHttpUnavailable),
        (503, KeilaHttpUnavailable),
        (302, KeilaUnavailable),
        (400, KeilaClientError),
        (402, KeilaClientError),
        (422, KeilaClientError),
    ],
)
async def test_status_code_mapping(status: int, exc_type: type[Exception]) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"errors": [{"status": str(status), "title": "Err"}]})

    async with KeilaClient(
        "https://keila.test", "k", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(exc_type):
            await client.list_senders()
