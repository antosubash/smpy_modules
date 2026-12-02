"""Typed data structures and client errors for Keila API v1."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sm_newsletter.core.errors import KeilaUnavailable


class KeilaClientError(KeilaUnavailable):
    """A 4xx client/validation rejection from Keila (400, 402, 404, 422)."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


class KeilaHttpUnavailable(KeilaUnavailable):
    """Keila returned a retryable HTTP status (429 or 5xx)."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        super().__init__(detail)


class PlaintextKeilaKey(RuntimeError):  # noqa: N818 - matches PlaintextPassword naming
    """The stored Keila API key is not encrypted; workers refuse to send it."""


def _require_id(raw: dict[str, Any]) -> str:
    value = raw.get("id")
    if value is None or not str(value).strip():
        raise KeilaUnavailable("Keila returned an item without an id")
    return str(value)


@dataclass(frozen=True)
class KeilaSender:
    id: str
    name: str
    from_email: str
    from_name: str
    reply_to_email: str | None = None
    reply_to_name: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> KeilaSender:
        return cls(
            id=_require_id(raw),
            name=str(raw.get("name") or ""),
            from_email=str(raw.get("from_email") or ""),
            from_name=str(raw.get("from_name") or ""),
            reply_to_email=_opt_str(raw.get("reply_to_email")),
            reply_to_name=_opt_str(raw.get("reply_to_name")),
        )


@dataclass(frozen=True)
class KeilaSegment:
    id: str
    name: str
    filter: dict[str, Any] | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> KeilaSegment:
        flt = raw.get("filter")
        return cls(
            id=_require_id(raw),
            name=str(raw.get("name") or ""),
            filter=flt if isinstance(flt, dict) else None,
        )


@dataclass(frozen=True)
class KeilaContact:
    id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    external_id: str | None = None
    status: str = "active"
    data: dict[str, Any] = field(default_factory=dict)
    inserted_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> KeilaContact:
        extra = raw.get("data")
        return cls(
            id=_require_id(raw),
            email=str(raw.get("email") or ""),
            first_name=_opt_str(raw.get("first_name")),
            last_name=_opt_str(raw.get("last_name")),
            external_id=_opt_str(raw.get("external_id")),
            status=str(raw.get("status") or "active"),
            data=dict(extra) if isinstance(extra, dict) else {},
            inserted_at=_opt_str(raw.get("inserted_at")),
            updated_at=_opt_str(raw.get("updated_at")),
        )


@dataclass(frozen=True)
class KeilaPage:
    items: list[KeilaContact]
    page: int
    page_count: int
    count: int


@dataclass(frozen=True)
class KeilaMessageResult:
    status_code: int
    message_id: str | None = None
    raw: dict[str, Any] | None = None


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val)
    return s if s else None


def extract_error_detail(status_code: int, body: Any) -> str:
    """Extract a short, safe error description from a parsed Keila error body."""
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            title = errors[0].get("title") or errors[0].get("detail")
            if isinstance(title, str) and title.strip():
                return title.strip()[:200]
        if isinstance(body.get("error"), str):
            return body["error"][:200]
    return f"Keila HTTP {status_code}"
