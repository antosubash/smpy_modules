"""Async HTTP client for Keila API v1 (0.30.2 & 0.40.2).

All request bodies are wrapped in ``{"data": {...}}``. Never logs API keys or
email addresses; never follows HTTP redirects (prevents Bearer token leakage).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from sm_newsletter.core.errors import KeilaAuthError, KeilaUnavailable
from sm_newsletter.keila.types import (
    KeilaClientError,
    KeilaContact,
    KeilaHttpUnavailable,
    KeilaMessageResult,
    KeilaPage,
    KeilaSegment,
    KeilaSender,
    extract_error_detail,
)
from sm_newsletter.keila.urls import encode_resource_id, normalise_base_url

_DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_MAX_PAGE_SIZE = 1000


def _error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return f"Keila HTTP {resp.status_code}"
    return extract_error_detail(resp.status_code, body)


class KeilaClient:
    """Async context manager wrapping ``httpx.AsyncClient`` for Keila API v1."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: httpx.Timeout | float = _DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cleaned = normalise_base_url(base_url)
        if not cleaned:
            raise ValueError("Keila base URL must not be empty")
        if not api_key or not api_key.strip():
            raise ValueError("Keila API key must not be empty")
        self._base_url = cleaned
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def __repr__(self) -> str:
        return f"KeilaClient(base_url={self._base_url!r})"

    async def __aenter__(self) -> KeilaClient:
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            follow_redirects=False,
            timeout=self._timeout,
            transport=self._transport,
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("KeilaClient must be used as an async context manager")
        return self._client

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        client = self._http()
        body = {"data": data} if data is not None else None
        try:
            resp = await client.request(method, path, params=params, json=body)
        except httpx.HTTPError as exc:
            raise KeilaUnavailable(f"Keila request failed ({type(exc).__name__})") from exc
        code = resp.status_code
        if code in (401, 403):
            raise KeilaAuthError()
        if code == 404 and allow_404:
            return resp
        if 300 <= code < 400:
            raise KeilaUnavailable(f"Keila returned unexpected redirect ({code})")
        if code == 429 or code >= 500:
            raise KeilaHttpUnavailable(code, f"Keila unavailable ({code})")
        if code >= 400:
            raise KeilaClientError(code, _error_detail(resp))
        return resp

    def _json_dict(self, resp: httpx.Response) -> dict[str, Any]:
        try:
            parsed = resp.json()
        except ValueError as exc:
            raise KeilaUnavailable("Keila returned non-JSON response") from exc
        if not isinstance(parsed, dict):
            raise KeilaUnavailable("Keila returned unexpected JSON payload")
        return parsed

    async def list_senders(self) -> list[KeilaSender]:
        resp = await self._request("GET", "/api/v1/senders")
        items = self._json_dict(resp).get("data")
        if not isinstance(items, list):
            return []
        return [KeilaSender.from_api(item) for item in items if isinstance(item, dict)]

    async def list_segments(self) -> list[KeilaSegment]:
        resp = await self._request("GET", "/api/v1/segments")
        items = self._json_dict(resp).get("data")
        if not isinstance(items, list):
            return []
        return [KeilaSegment.from_api(item) for item in items if isinstance(item, dict)]

    async def get_segment(self, segment_id: str) -> KeilaSegment | None:
        resp = await self._request(
            "GET", f"/api/v1/segments/{encode_resource_id(segment_id)}", allow_404=True
        )
        if resp.status_code == 404:
            return None
        item = self._json_dict(resp).get("data")
        return KeilaSegment.from_api(item) if isinstance(item, dict) else None

    async def list_contacts(
        self,
        filter_obj: dict[str, Any] | None = None,
        *,
        page: int = 0,
        page_size: int = 50,
    ) -> KeilaPage:
        size = min(max(page_size, 1), _MAX_PAGE_SIZE)
        params: dict[str, Any] = {"paginate[page]": max(page, 0), "paginate[page_size]": size}
        if filter_obj is not None:
            params["filter"] = json.dumps(filter_obj, separators=(",", ":"))
        resp = await self._request("GET", "/api/v1/contacts", params=params)
        body = self._json_dict(resp)
        raw_items = body.get("data")
        items = (
            [KeilaContact.from_api(item) for item in raw_items if isinstance(item, dict)]
            if isinstance(raw_items, list)
            else []
        )
        meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
        return KeilaPage(
            items=items,
            page=_meta_int(meta, "page", page),
            page_count=_meta_int(meta, "page_count", 0),
            count=_meta_int(meta, "count", len(items)),
        )

    async def iter_contacts(
        self, filter_obj: dict[str, Any] | None = None, *, page_size: int = 200
    ) -> AsyncIterator[KeilaContact]:
        page = 0
        while True:
            result = await self.list_contacts(filter_obj, page=page, page_size=page_size)
            for contact in result.items:
                yield contact
            if not result.items or page + 1 >= result.page_count:
                break
            page += 1

    async def get_contact(self, contact_id: str) -> KeilaContact | None:
        resp = await self._request(
            "GET", f"/api/v1/contacts/{encode_resource_id(contact_id)}", allow_404=True
        )
        if resp.status_code == 404:
            return None
        item = self._json_dict(resp).get("data")
        return KeilaContact.from_api(item) if isinstance(item, dict) else None

    async def create_contact(
        self,
        email: str,
        *,
        first_name: str | None = None,
        last_name: str | None = None,
        external_id: str | None = None,
        status: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> KeilaContact:
        payload: dict[str, Any] = {"email": email}
        if first_name is not None:
            payload["first_name"] = first_name
        if last_name is not None:
            payload["last_name"] = last_name
        if external_id is not None:
            payload["external_id"] = external_id
        if status is not None:
            payload["status"] = status
        if data is not None:
            payload["data"] = data
        resp = await self._request("POST", "/api/v1/contacts", data=payload)
        item = self._json_dict(resp).get("data")
        if not isinstance(item, dict):
            raise KeilaUnavailable("Keila create_contact returned unexpected payload")
        return KeilaContact.from_api(item)

    async def update_contact_status(self, contact_id: str, status: str) -> KeilaContact:
        resp = await self._request(
            "PATCH", f"/api/v1/contacts/{encode_resource_id(contact_id)}", data={"status": status}
        )
        item = self._json_dict(resp).get("data")
        if not isinstance(item, dict):
            raise KeilaUnavailable("Keila update_contact_status returned unexpected payload")
        return KeilaContact.from_api(item)

    async def delete_contact(self, contact_id: str) -> None:
        await self._request("DELETE", f"/api/v1/contacts/{encode_resource_id(contact_id)}")

    async def send_message(
        self,
        sender_id: str,
        subject: str,
        html_body: str,
        text_body: str,
        *,
        contact_id: str | None = None,
        recipient_email: str | None = None,
    ) -> KeilaMessageResult:
        if bool(contact_id) == bool(recipient_email):
            raise ValueError("Exactly one of contact_id or recipient_email must be provided")
        # Keila rejects unknown fields with 400 (additionalProperties: false).
        payload: dict[str, Any] = {
            "sender_id": sender_id,
            "type": "html" if html_body else "text",
            "subject": subject,
        }
        if html_body:
            payload["html_body"] = html_body
        if text_body:
            payload["text_body"] = text_body
        if contact_id:
            payload["contact_id"] = contact_id
        else:
            payload["recipient_email"] = recipient_email
        resp = await self._request("POST", "/api/v1/messages", data=payload)
        body = self._json_dict(resp) if resp.content else {}
        data_obj = body.get("data") if isinstance(body.get("data"), dict) else None
        msg_id = str(data_obj["id"]) if data_obj and "id" in data_obj else None
        return KeilaMessageResult(status_code=resp.status_code, message_id=msg_id, raw=data_obj)


def _meta_int(meta: dict[str, Any], key: str, default: int) -> int:
    raw = meta.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise KeilaUnavailable(f"Keila returned non-integer meta.{key}")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise KeilaUnavailable(f"Keila returned non-integer meta.{key}") from None
