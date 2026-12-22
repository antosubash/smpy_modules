"""Unit tests for per-tenant KeilaConfig persistence and key handling."""

from __future__ import annotations

import pytest
from sm_newsletter.core import crypto
from sm_newsletter.core.errors import InvalidKeilaConfig
from sm_newsletter.core.tenancy import tenant_scope
from sm_newsletter.keila.config import (
    clear_default_url_api_keys,
    get_keila_config,
    refuse_plaintext_keila_key,
    resolve_keila_config,
    set_keila_api_key,
    update_keila_config,
)
from sm_newsletter.keila.types import PlaintextKeilaKey
from sm_newsletter.models.keila import KeilaConfig


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(crypto.sealed, "_app", None)
    monkeypatch.setattr(crypto.sealed, "_provider", lambda: "test-keila-secret")


async def test_resolve_defaults_when_no_row(db) -> None:
    resolved = await resolve_keila_config(db, "default", "https://default.keila.test")
    assert resolved.enabled is False
    assert resolved.base_url == ""
    assert resolved.effective_base_url == "https://default.keila.test"
    assert resolved.has_api_key is False
    assert resolved.api_key == ""
    assert resolved.is_ready is False


async def test_set_api_key_encrypts_and_resolves(db) -> None:
    await update_keila_config(db, "default", enabled=True, sender_id="ms_1")
    cfg = await set_keila_api_key(db, "default", "keila-secret-123")
    assert crypto.is_encrypted(cfg.api_key_enc)
    assert "keila-secret-123" not in cfg.api_key_enc

    resolved = await resolve_keila_config(db, "default", "https://default.keila.test")
    assert resolved.has_api_key is True
    assert resolved.api_key == "keila-secret-123"
    assert resolved.is_ready is True


async def test_changing_base_url_clears_api_key(db) -> None:
    await update_keila_config(db, "default", base_url="https://one.keila.test/")
    await set_keila_api_key(db, "default", "key-one")

    # Resending equivalent normalised URL keeps the key.
    cfg, cleared = await update_keila_config(db, "default", base_url="https://one.keila.test")
    assert cleared is False
    assert cfg.api_key_enc != ""

    # Changing host clears the key.
    cfg, cleared = await update_keila_config(db, "default", base_url="https://two.keila.test")
    assert cleared is True
    assert cfg.api_key_enc == ""
    assert cfg.base_url == "https://two.keila.test"


async def test_invalid_api_key_and_url_rejected(db) -> None:
    with pytest.raises(InvalidKeilaConfig):
        await set_keila_api_key(db, "default", "   ")
    with pytest.raises(InvalidKeilaConfig):
        await set_keila_api_key(db, "default", "a" * 1025)
    with pytest.raises(InvalidKeilaConfig):
        await update_keila_config(db, "default", base_url="ftp://bad.example.org")


def test_refuse_plaintext_keila_key() -> None:
    plain = KeilaConfig(tenant_id="default", api_key_enc="raw-plaintext-key")
    with pytest.raises(PlaintextKeilaKey, match="keila-api-key") as exc_info:
        refuse_plaintext_keila_key(plain)
    assert "raw-plaintext-key" not in str(exc_info.value)

    encrypted = KeilaConfig(tenant_id="default", api_key_enc=crypto.encrypt_value("secret"))
    refuse_plaintext_keila_key(encrypted)


@pytest.mark.unbound_tenant
async def test_clear_default_url_api_keys_clears_inheriting_tenants_only(db_state) -> None:
    async with db_state.session_factory() as s1:
        with tenant_scope("t1"):
            await update_keila_config(s1, "t1", enabled=True, base_url="")
            await set_keila_api_key(s1, "t1", "k1")
            await s1.commit()
    async with db_state.session_factory() as s2:
        with tenant_scope("t2"):
            await update_keila_config(s2, "t2", enabled=True, base_url="https://custom.keila.test")
            await set_keila_api_key(s2, "t2", "k2")
            await s2.commit()
    async with db_state.session_factory() as s3:
        with tenant_scope("t3"):
            await update_keila_config(s3, "t3", enabled=True, base_url="")
            await set_keila_api_key(s3, "t3", "k3")
            await s3.commit()

    async with db_state.session_factory() as s_clear:
        with tenant_scope("t1"):
            cleared_count = await clear_default_url_api_keys(s_clear)
            await s_clear.commit()
    assert cleared_count == 2

    async with db_state.session_factory() as s_check1:
        with tenant_scope("t1"):
            c1 = await get_keila_config(s_check1, "t1")
            assert c1 is not None and c1.api_key_enc == ""
    async with db_state.session_factory() as s_check3:
        with tenant_scope("t3"):
            c3 = await get_keila_config(s_check3, "t3")
            assert c3 is not None and c3.api_key_enc == ""
    async with db_state.session_factory() as s_check2:
        with tenant_scope("t2"):
            c2 = await get_keila_config(s_check2, "t2")
            assert c2 is not None and crypto.decrypt_value(c2.api_key_enc, "keila_api_key") == "k2"
