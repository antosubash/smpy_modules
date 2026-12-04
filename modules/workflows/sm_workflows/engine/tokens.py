"""Resume tokens: minting, hashing, and the token rows.

``raw = urlsafe_b64(HMAC-SHA256(derive_key(secret, TOKEN_KEY_INFO),
run_id|name|nonce))``. Only the nonce and ``sha256(raw)`` are stored, so a
database leak alone yields no usable token, while a replay recomputes the
same raw string from the nonce. Nothing here commits.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from simple_module_core.runtime.crypto import derive_key
from simple_module_core.runtime.datetimes import utcnow
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from sm_workflows.core.constants import TOKEN_KEY_INFO
from sm_workflows.core.secret import resolve_secret
from sm_workflows.core.status import StepKind, StepStatus
from sm_workflows.models import WorkflowStep, WorkflowToken

__all__ = [
    "MAX_TOKEN_TTL",
    "NO_DEADLINE",
    "TokenRow",
    "close_token",
    "consume",
    "create_token",
    "delivered",
    "get_token",
    "get_token_by_hash",
    "has_delivery",
    "hash_token",
    "mint",
    "reopen",
    "tighten",
]

MAX_TOKEN_TTL: Final = timedelta(days=30)
# The expiry of the implicit token behind a ``wait_for`` with no timeout. Its
# raw string is never handed out (only ``resume_by_name`` reaches it), so the
# bearer cap ``MAX_TOKEN_TTL`` does not apply: the wait has no deadline and its
# token never expires. 9999-01-01 (not 12-31) keeps any timezone shift in range.
NO_DEADLINE: Final = datetime(9999, 1, 1, tzinfo=UTC)


def mint(run_id: str, name: str, nonce: str) -> str:
    key = derive_key(resolve_secret(), TOKEN_KEY_INFO)
    digest = hmac.new(key, f"{run_id}|{name}|{nonce}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class TokenRow:
    """A token row as read now (plain values: never a stale ORM object)."""

    id: int
    run_id: str
    name: str
    nonce: str
    user_id: str | None
    role: str | None
    expires_at: datetime
    consumed_at: datetime | None
    payload: Any


_COLUMNS = (
    col(WorkflowToken.id),
    col(WorkflowToken.run_id),
    col(WorkflowToken.name),
    col(WorkflowToken.nonce),
    col(WorkflowToken.user_id),
    col(WorkflowToken.role),
    col(WorkflowToken.expires_at),
    col(WorkflowToken.consumed_at),
    col(WorkflowToken.payload),
)


async def _one(db: AsyncSession, *where: Any) -> TokenRow | None:
    row = (await db.execute(select(*_COLUMNS).where(*where))).first()
    return TokenRow(*row) if row is not None else None


async def get_token(
    db: AsyncSession, run_id: str, name: str, *, tenant_id: str | None = None
) -> TokenRow | None:
    where = [col(WorkflowToken.run_id) == run_id, col(WorkflowToken.name) == name]
    if tenant_id is not None:
        where.append(col(WorkflowToken.tenant_id) == tenant_id)
    return await _one(db, *where)


async def get_token_by_hash(db: AsyncSession, token_hash: str, tenant_id: str) -> TokenRow | None:
    return await _one(
        db,
        col(WorkflowToken.token_hash) == token_hash,
        col(WorkflowToken.tenant_id) == tenant_id,
    )


async def create_token(
    db: AsyncSession,
    run_id: str,
    name: str,
    *,
    expires_at: datetime,
    user_id: str | None = None,
    role: str | None = None,
) -> str:
    """Insert the row for wait ``name`` and return its raw token."""
    nonce = secrets.token_urlsafe(32)
    raw = mint(run_id, name, nonce)
    db.add(
        WorkflowToken(
            run_id=run_id,
            name=name,
            token_hash=hash_token(raw),
            nonce=nonce,
            user_id=user_id,
            role=role,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return raw


async def bind(db: AsyncSession, token_id: int, *, user_id: str | None, role: str | None) -> bool:
    """Give an unbound, unconsumed token (a start-time claim) its actor binding."""
    stmt = (
        update(WorkflowToken)
        .where(
            col(WorkflowToken.id) == token_id,
            col(WorkflowToken.user_id).is_(None),
            col(WorkflowToken.role).is_(None),
            col(WorkflowToken.consumed_at).is_(None),
        )
        .values(user_id=user_id, role=role)
        .execution_options(synchronize_session=False)
    )
    return (await db.execute(stmt)).rowcount == 1  # type: ignore[attr-defined]


async def tighten(db: AsyncSession, token_id: int, expires_at: datetime) -> bool:
    """Bring the token's expiry forward to ``expires_at`` (never push it back)."""
    stmt = (
        update(WorkflowToken)
        .where(col(WorkflowToken.id) == token_id, col(WorkflowToken.expires_at) > expires_at)
        .values(expires_at=expires_at)
        .execution_options(synchronize_session=False)
    )
    return (await db.execute(stmt)).rowcount == 1  # type: ignore[attr-defined]


async def reopen(db: AsyncSession, token_id: int) -> bool:
    """Undo a consume whose payload the wait rejected: the token is open again
    (same expiry and binding). Conditional on it still being consumed."""
    stmt = (
        update(WorkflowToken)
        .where(col(WorkflowToken.id) == token_id, col(WorkflowToken.consumed_at).is_not(None))
        .values(consumed_at=None, payload=None)
        .execution_options(synchronize_session=False)
    )
    return (await db.execute(stmt)).rowcount == 1  # type: ignore[attr-defined]


def _same(column: Any, value: str | None) -> Any:
    return column.is_(None) if value is None else column == value


async def consume(db: AsyncSession, row: TokenRow, payload: Any) -> bool:
    """The single-use gate: one atomic conditional update.

    It also requires the actor binding the caller checked (``row``): a claim
    bound by ``run.token`` between that check and this update is not consumed.
    """
    now = utcnow()
    stmt = (
        update(WorkflowToken)
        .where(
            col(WorkflowToken.id) == row.id,
            col(WorkflowToken.consumed_at).is_(None),
            col(WorkflowToken.expires_at) > now,
            _same(col(WorkflowToken.user_id), row.user_id),
            _same(col(WorkflowToken.role), row.role),
        )
        .values(consumed_at=now, payload=payload)
        .execution_options(synchronize_session=False)
    )
    return (await db.execute(stmt)).rowcount == 1  # type: ignore[attr-defined]


async def close_token(db: AsyncSession, run_id: str, name: str | None = None) -> int:
    """Expire the run's unconsumed token(s) now (one name, or all); the count closed."""
    stmt = update(WorkflowToken).where(
        col(WorkflowToken.run_id) == run_id, col(WorkflowToken.consumed_at).is_(None)
    )
    if name is not None:
        stmt = stmt.where(col(WorkflowToken.name) == name)
    stmt = stmt.values(expires_at=utcnow()).execution_options(synchronize_session=False)
    return (await db.execute(stmt)).rowcount  # type: ignore[attr-defined]


def delivered(run_id: Any) -> Any:
    """``EXISTS``: a payload is waiting for a wait the run is parked on.

    ``run_id`` is a literal id or, for a sweep over many runs, the outer
    ``WorkflowRun.id`` column (the subquery then correlates to it).
    """
    parked = select(col(WorkflowStep.name)).where(
        col(WorkflowStep.run_id) == run_id,
        col(WorkflowStep.kind) == StepKind.WAIT.value,
        col(WorkflowStep.status) == StepStatus.WAITING.value,
    )
    return (
        select(col(WorkflowToken.id))
        .where(
            col(WorkflowToken.run_id) == run_id,
            col(WorkflowToken.consumed_at).is_not(None),
            col(WorkflowToken.name).in_(parked),
        )
        .exists()
    )


async def has_delivery(db: AsyncSession, run_id: str) -> bool:
    """Is a payload waiting for a wait the run is parked on?"""
    return bool((await db.execute(select(delivered(run_id)))).scalar())
