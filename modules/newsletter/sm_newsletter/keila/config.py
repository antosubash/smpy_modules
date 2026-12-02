"""Database persistence and resolution for per-tenant Keila configuration."""

from __future__ import annotations

from dataclasses import dataclass, field

from simple_module_db import mark_written
from simple_module_db.scoping.tenancy import all_tenants as db_all_tenants
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from sm_newsletter.core import crypto
from sm_newsletter.core.errors import InvalidKeilaConfig
from sm_newsletter.core.tenancy import all_tenants
from sm_newsletter.keila.types import PlaintextKeilaKey
from sm_newsletter.keila.urls import normalise_base_url
from sm_newsletter.models.keila import KeilaConfig

KEILA_API_KEY_ENDPOINT = "PUT /api/newsletter/settings/keila-api-key"
MAX_API_KEY_LEN = 1024


@dataclass(frozen=True)
class ResolvedKeilaConfig:
    """Effective Keila configuration for one tenant, with decrypted API key."""

    enabled: bool
    base_url: str
    effective_base_url: str
    api_key: str = field(repr=False)
    has_api_key: bool
    sender_id: str

    @property
    def is_ready(self) -> bool:
        return bool(self.enabled and self.effective_base_url and self.api_key and self.sender_id)


def refuse_plaintext_keila_key(cfg: KeilaConfig) -> None:
    """Raise :class:`PlaintextKeilaKey` if a stored key has no ``enc:`` prefix."""
    stored = cfg.api_key_enc
    if stored and not crypto.is_encrypted(stored):
        raise PlaintextKeilaKey(
            "the stored Keila API key is not encrypted; "
            f"save it again with {KEILA_API_KEY_ENDPOINT}"
        )


async def get_keila_config(session: AsyncSession, tenant_id: str) -> KeilaConfig | None:
    """Return the tenant's :class:`KeilaConfig` row, or ``None`` if unset."""
    stmt = select(KeilaConfig).where(col(KeilaConfig.tenant_id) == tenant_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def resolve_keila_config(
    session: AsyncSession,
    tenant_id: str,
    default_base_url: str,
    *,
    refuse_plaintext: bool = False,
) -> ResolvedKeilaConfig:
    """Resolve effective URL and decrypted API key for ``tenant_id``."""
    cfg = await get_keila_config(session, tenant_id)
    if cfg is None:
        return ResolvedKeilaConfig(
            enabled=False,
            base_url="",
            effective_base_url=default_base_url,
            api_key="",
            has_api_key=False,
            sender_id="",
        )
    if refuse_plaintext:
        refuse_plaintext_keila_key(cfg)
    api_key = crypto.decrypt_value(cfg.api_key_enc, "keila_api_key") if cfg.api_key_enc else ""
    effective_base_url = cfg.base_url or default_base_url
    return ResolvedKeilaConfig(
        enabled=cfg.enabled,
        base_url=cfg.base_url,
        effective_base_url=effective_base_url,
        api_key=api_key,
        has_api_key=bool(cfg.api_key_enc),
        sender_id=cfg.sender_id,
    )


async def update_keila_config(
    session: AsyncSession,
    tenant_id: str,
    *,
    enabled: bool | None = None,
    base_url: str | None = None,
    sender_id: str | None = None,
) -> tuple[KeilaConfig, bool]:
    """Create or update the tenant's Keila config.

    Changing ``base_url`` clears ``api_key_enc`` in the same transaction so the
    stored key is never sent to a different host. Returns ``(cfg, api_key_cleared)``.
    """
    cfg = await get_keila_config(session, tenant_id)
    if cfg is None:
        cfg = KeilaConfig(tenant_id=tenant_id)
        session.add(cfg)

    api_key_cleared = False
    if base_url is not None:
        try:
            normalised = normalise_base_url(base_url)
        except ValueError:
            raise InvalidKeilaConfig("Keila base URL is not valid") from None
        if normalised != cfg.base_url:
            if cfg.api_key_enc:
                api_key_cleared = True
            cfg.api_key_enc = ""
            cfg.base_url = normalised
    if enabled is not None:
        cfg.enabled = enabled
    if sender_id is not None:
        cfg.sender_id = sender_id

    await session.flush()
    return cfg, api_key_cleared


async def set_keila_api_key(session: AsyncSession, tenant_id: str, api_key: str) -> KeilaConfig:
    """Validate, encrypt and store the tenant's Keila API key."""
    if not api_key.strip() or len(api_key) > MAX_API_KEY_LEN:
        raise InvalidKeilaConfig("The API key must be 1 to 1024 characters and not blank")
    try:
        api_key.encode()
    except UnicodeEncodeError:
        raise InvalidKeilaConfig("The API key is not valid UTF-8") from None

    cfg = await get_keila_config(session, tenant_id)
    if cfg is None:
        cfg = KeilaConfig(tenant_id=tenant_id)
        session.add(cfg)
    cfg.api_key_enc = crypto.encrypt_value(api_key)
    await session.flush()
    return cfg


async def clear_default_url_api_keys(session: AsyncSession) -> int:
    """Clear stored API keys for every tenant inheriting the system default URL.

    Uses an explicitly unscoped Core table update so it clears across all
    tenants in one statement inside the caller's transaction when
    ``keila_default_base_url`` changes.
    """
    tbl = KeilaConfig.__table__  # ty: ignore[unresolved-attribute]  # pyright: ignore[reportAttributeAccessIssue]
    stmt = all_tenants(
        update(tbl)
        .where(tbl.c.base_url == "", tbl.c.api_key_enc != "")
        .values(api_key_enc="")
    )
    with db_all_tenants():
        result = await session.execute(stmt)
    mark_written(session)
    return int(result.rowcount or 0)
