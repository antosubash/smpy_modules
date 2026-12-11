"""``notify()``: write inbox and delivery rows in the caller's transaction."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from sm_notifications.contracts import _observers
from sm_notifications.contracts.kinds import get_kind
from sm_notifications.contracts.types import NotificationKind
from sm_notifications.core import constants, live
from sm_notifications.core.links import check_link
from sm_notifications.core.settings import current_origin, current_settings
from sm_notifications.core.tenancy import (
    DEFAULT_TENANT,
    TenantUnbound,
    bound_tenant,
    tenant_scope,
    valid_tenant,
)
from sm_notifications.delivery.kick import kick_after_commit
from sm_notifications.models import Delivery, Notification
from sm_notifications.preferences.resolve import channels_for, email_modes

__all__ = ["notify", "notify_in_worker"]


def _canonical(user: str) -> str:
    """A UUID-shaped id in the canonical form the inbox matches; any other id as given."""
    try:
        return str(uuid.UUID(user))
    except ValueError:
        return user


def _validate(
    recipients: Sequence[str],
    title: str,
    body: str | None,
    link: str | None,
    key: str | None,
    *,
    public_origin: str,
) -> None:
    if len(recipients) > constants.MAX_RECIPIENTS:
        raise ValueError(f"at most {constants.MAX_RECIPIENTS} recipients per call")
    if any(not r or len(r) > constants.USER_ID_LEN for r in recipients):
        raise ValueError(f"a recipient id must be 1-{constants.USER_ID_LEN} characters")
    if not title or len(title) > constants.TITLE_LEN:
        raise ValueError(f"title must be 1-{constants.TITLE_LEN} characters")
    if body is not None and len(body) > constants.BODY_LEN:
        raise ValueError(f"body must be at most {constants.BODY_LEN} characters")
    if "\0" in title or (body is not None and "\0" in body):
        raise ValueError("title and body must not contain NUL characters")
    if key is not None and len(key) > constants.DEDUPE_KEY_LEN:
        raise ValueError(f"dedupe_key must be at most {constants.DEDUPE_KEY_LEN} characters")
    if link is not None:
        check_link(link, public_origin)


async def _already_notified(db: Any, tenant: str, users: list[str], key: str) -> set[str]:
    rows = await db.execute(
        select(col(Notification.user_id)).where(
            col(Notification.tenant_id) == tenant,
            col(Notification.dedupe_key) == key,
            col(Notification.user_id).in_(users),
        )
    )
    return set(rows.scalars().all())


async def _notify(
    db: Any,
    *,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str | None,
    link: str | None,
    dedupe_key: str | None,
    public_origin: str,
    email_enabled: bool,
) -> list[uuid.UUID]:
    tenant = bound_tenant()
    spec = get_kind(kind)
    recipients = [_canonical(r) for r in recipients]
    _validate(recipients, title, body, link, dedupe_key, public_origin=public_origin)
    users = list(dict.fromkeys(recipients))
    content = {"kind": kind, "title": title, "body": body, "link": link, "dedupe_key": dedupe_key}
    try:
        async with db.begin_nested():
            notified, created, emailed = await _insert(
                db, tenant, users, spec, content, email_enabled=email_enabled
            )
    except IntegrityError:
        if dedupe_key is None:
            raise
        # Another transaction wrote the same key since the check: that recipient's
        # repeat is a no-op. The savepoint undid this batch; write it once more.
        async with db.begin_nested():
            notified, created, emailed = await _insert(
                db, tenant, users, spec, content, email_enabled=email_enabled
            )
    for user in notified:
        for observer in _observers.observers:
            observer(user, kind, title, body, link)
    if emailed:
        kick_after_commit(db)
    live.after_commit(db, notified)
    return created


async def notify(
    db: Any,
    *,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]:
    """Notify ``recipients`` (user ids) in ``db``'s transaction; never commits.

    Returns the ids of the notifications created. A recipient who already has
    one with ``dedupe_key`` is skipped, also when a concurrent call wrote it first;
    a recipient whose ``in_app`` preference for the kind is off gets nothing. Email
    rows follow the recipient's mode.
    """
    return await _notify(
        db,
        recipients=recipients,
        kind=kind,
        title=title,
        body=body,
        link=link,
        dedupe_key=dedupe_key,
        public_origin=current_origin(),
        email_enabled=current_settings().email_enabled,
    )


def _is_multi_tenant() -> bool:
    from background_tasks.core import sync_db

    from sm_notifications.core import settings as st
    from sm_notifications.core.tenancy import TenancyMode, mode_of

    app = st.live_app()
    if app is not None and mode_of(app) is TenancyMode.MULTI:
        return True
    if st.installed_tenancy() is TenancyMode.MULTI:
        return True
    return bool(sync_db.engine_tenancy().tenant_strict)


def _resolve_worker_tenant(tenant_id: str | None) -> str:
    from simple_module_db.models.listeners import current_tenant_id

    if tenant_id is not None:
        if not valid_tenant(tenant_id):
            raise ValueError(f"not a valid tenant id: {tenant_id!r}")
        return tenant_id
    bound = current_tenant_id.get()
    if bound is not None:
        if not valid_tenant(bound):
            raise ValueError(f"not a valid tenant id: {bound!r}")
        return bound
    if _is_multi_tenant():
        raise TenantUnbound(
            "tenant_id is required when notifying from a worker on a multi-tenant host"
        )
    return DEFAULT_TENANT


async def _resolve_worker_context(db: Any) -> tuple[str, bool]:
    """Resolve ``(public_origin, email_enabled)`` from the live app, installed
    services, or the worker's headless app hydrated from the database."""
    from sm_notifications.core import settings as st
    from sm_notifications.delivery.worker_app import delivery_runtime

    app = st.live_app()
    if app is not None:
        return (
            st.origin_of(app) or st.current_origin(),
            st.current_settings(app).email_enabled,
        )
    if st.has_installed_services():
        return st.current_origin(), st.current_settings().email_enabled
    runtime = await delivery_runtime(db)
    if runtime is not None:
        return runtime.public_base_url, runtime.settings.email_enabled
    return "", st.current_settings().email_enabled


async def notify_in_worker(
    *,
    tenant_id: str | None = None,
    recipients: Sequence[str],
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
) -> list[uuid.UUID]:
    """Notify ``recipients`` from a Celery worker or workflow step (outside a request).

    Opens its own async session on the worker database under ``tenant_id`` (required
    on a multi-tenant host unless a tenant is already bound; defaults to ``"default"``
    on a single-tenant host), resolves the host's public origin and notification
    settings, writes the rows, and commits so delivery and live updates are kicked.
    """
    from sm_notifications.core.worker import worker_session_factory

    tenant = _resolve_worker_tenant(tenant_id)
    with tenant_scope(tenant):
        async with worker_session_factory()() as db:
            public_origin, email_enabled = await _resolve_worker_context(db)
            created = await _notify(
                db,
                recipients=recipients,
                kind=kind,
                title=title,
                body=body,
                link=link,
                dedupe_key=dedupe_key,
                public_origin=public_origin,
                email_enabled=email_enabled,
            )
            await db.commit()
    return created


async def _insert(
    db: Any,
    tenant: str,
    users: list[str],
    spec: NotificationKind,
    content: dict[str, Any],
    *,
    email_enabled: bool,
) -> tuple[list[str], list[uuid.UUID], bool]:
    """Write the rows; the users notified, the notification ids and whether any email row."""
    key = content["dedupe_key"]
    if key is not None and users:
        done = await _already_notified(db, tenant, users, key)
        users = [u for u in users if u not in done]
    channels = await channels_for(db, users, spec)
    modes = await email_modes(db, users)
    created: list[uuid.UUID] = []
    notified: list[str] = []
    deliveries: list[Delivery] = []
    for user in users:
        if constants.CHANNEL_IN_APP not in channels[user]:
            continue
        note = Notification(user_id=user, **content)
        db.add(note)
        created.append(note.id)
        notified.append(user)
        mode = modes[user]
        if (
            email_enabled
            and constants.CHANNEL_EMAIL in channels[user]
            and mode != constants.EMAIL_MODE_OFF
        ):
            digest = mode == constants.EMAIL_MODE_DAILY and spec.digestible
            deliveries.append(
                Delivery(
                    notification_id=note.id,
                    user_id=user,
                    channel=constants.CHANNEL_EMAIL,
                    status=constants.STATUS_DIGEST if digest else constants.STATUS_PENDING,
                )
            )
    if created:
        await db.flush()  # notifications first: deliveries reference them
    if deliveries:
        db.add_all(deliveries)
        await db.flush()
    return notified, created, bool(deliveries)
