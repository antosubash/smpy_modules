"""Admin JSON API for per-tenant Keila settings, connection test, senders and segments."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from simple_module_db.engine.deps import get_db
from simple_module_hosting.auth.permissions import RequiresPermission
from sqlalchemy.ext.asyncio import AsyncSession

from sm_newsletter.core import constants
from sm_newsletter.core.errors import (
    InvalidKeilaConfig,
    KeilaAuthError,
    KeilaNotConfigured,
    KeilaUnavailable,
    SmtpPasswordUnreadable,
)
from sm_newsletter.core.tenancy import bind_admin, bound_tenant
from sm_newsletter.keila.client import KeilaClient
from sm_newsletter.keila.config import (
    ResolvedKeilaConfig,
    resolve_keila_config,
    set_keila_api_key,
    update_keila_config,
)
from sm_newsletter.web.schemas.campaigns import parse_payload
from sm_newsletter.web.schemas.keila import (
    KeilaApiKeyOut,
    KeilaApiKeyUpdate,
    KeilaSegmentOut,
    KeilaSegmentsOut,
    KeilaSenderOut,
    KeilaSendersOut,
    KeilaSettingsOut,
    KeilaSettingsSaved,
    KeilaSettingsUpdate,
    KeilaTestOut,
)

# ``bind_admin`` first so ``get_db`` commits while the tenant is still bound.
router = APIRouter(dependencies=[Depends(bind_admin)])

_VIEW = [Depends(RequiresPermission(constants.PERM_VIEW))]
_MANAGE = [Depends(RequiresPermission(constants.PERM_MANAGE))]
_EDIT = [
    Depends(RequiresPermission(constants.PERM_MANAGE)),
    Depends(RequiresPermission(constants.PERM_SETTINGS_EDIT)),
]


def _default_url(request: Request) -> str:
    return str(request.app.state.sm_newsletter.settings.keila_default_base_url or "")


def _settings_out(resolved: ResolvedKeilaConfig) -> KeilaSettingsOut:
    return KeilaSettingsOut(
        enabled=resolved.enabled,
        base_url=resolved.base_url,
        effective_base_url=resolved.effective_base_url,
        has_api_key=resolved.has_api_key,
        sender_id=resolved.sender_id,
    )


@router.get("/settings/keila", response_model=KeilaSettingsOut, dependencies=_MANAGE)
async def get_keila_settings(
    request: Request, db: AsyncSession = Depends(get_db)
) -> KeilaSettingsOut:
    resolved = await resolve_keila_config(db, bound_tenant(), _default_url(request))
    return _settings_out(resolved)


@router.put("/settings/keila", response_model=KeilaSettingsSaved, dependencies=_EDIT)
async def put_keila_settings(
    request: Request,
    payload: Any = Body(...),
    db: AsyncSession = Depends(get_db),
) -> KeilaSettingsSaved:
    body = parse_payload(KeilaSettingsUpdate, payload, error=InvalidKeilaConfig)
    data = body.model_dump(exclude_unset=True)
    _, cleared = await update_keila_config(
        db,
        bound_tenant(),
        enabled=data.get("enabled"),
        base_url=data.get("base_url"),
        sender_id=data.get("sender_id"),
    )
    resolved = await resolve_keila_config(db, bound_tenant(), _default_url(request))
    return KeilaSettingsSaved(**_settings_out(resolved).model_dump(), api_key_cleared=cleared)


@router.put("/settings/keila-api-key", response_model=KeilaApiKeyOut, dependencies=_EDIT)
async def put_keila_api_key(
    payload: Any = Body(...),
    db: AsyncSession = Depends(get_db),
) -> KeilaApiKeyOut:
    # Unparsed body + parse_payload: never echo the submitted API key on 422.
    body = parse_payload(KeilaApiKeyUpdate, payload, error=InvalidKeilaConfig)
    cfg = await set_keila_api_key(db, bound_tenant(), body.api_key)
    return KeilaApiKeyOut(has_api_key=bool(cfg.api_key_enc))


@router.post("/settings/keila/test", response_model=KeilaTestOut, dependencies=_MANAGE)
async def test_keila_connection(
    request: Request, db: AsyncSession = Depends(get_db)
) -> KeilaTestOut:
    try:
        resolved = await resolve_keila_config(db, bound_tenant(), _default_url(request))
    except SmtpPasswordUnreadable:
        return KeilaTestOut(ok=False, senders=[], error_code=KeilaNotConfigured.code)
    if not resolved.effective_base_url or not resolved.api_key:
        return KeilaTestOut(ok=False, senders=[], error_code=KeilaNotConfigured.code)
    try:
        async with KeilaClient(resolved.effective_base_url, resolved.api_key) as client:
            senders = await client.list_senders()
    except KeilaAuthError:
        return KeilaTestOut(ok=False, senders=[], error_code=KeilaAuthError.code)
    except KeilaUnavailable:
        return KeilaTestOut(ok=False, senders=[], error_code=KeilaUnavailable.code)
    return KeilaTestOut(
        ok=True,
        senders=[KeilaSenderOut(**asdict(s)) for s in senders],
        error_code=None,
    )


@router.get("/keila/senders", response_model=KeilaSendersOut, dependencies=_MANAGE)
async def list_keila_senders(
    request: Request, db: AsyncSession = Depends(get_db)
) -> KeilaSendersOut:
    resolved = await resolve_keila_config(db, bound_tenant(), _default_url(request))
    if not resolved.effective_base_url or not resolved.api_key:
        raise KeilaNotConfigured()
    async with KeilaClient(resolved.effective_base_url, resolved.api_key) as client:
        senders = await client.list_senders()
    return KeilaSendersOut(items=[KeilaSenderOut(**asdict(s)) for s in senders])


@router.get("/keila/segments", response_model=KeilaSegmentsOut, dependencies=_VIEW)
async def list_keila_segments(
    request: Request, db: AsyncSession = Depends(get_db)
) -> KeilaSegmentsOut:
    resolved = await resolve_keila_config(db, bound_tenant(), _default_url(request))
    if not resolved.enabled or not resolved.effective_base_url or not resolved.api_key:
        raise KeilaNotConfigured()
    async with KeilaClient(resolved.effective_base_url, resolved.api_key) as client:
        segments = await client.list_segments()
    return KeilaSegmentsOut(items=[KeilaSegmentOut(**asdict(s)) for s in segments])
