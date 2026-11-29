from __future__ import annotations

from pathlib import Path

from simple_module_core.access.permissions import PermissionRegistry, grants
from sm_billing.core import constants as c
from sm_billing.core.settings import BillingSettings
from sm_billing.module import BillingModule


def test_settings_ignore_environment(monkeypatch):
    monkeypatch.setenv("SM_BILLING_PROVIDER", "stripe")
    monkeypatch.setenv("PROVIDER", "stripe")
    assert BillingSettings().provider == c.PROVIDER_MANUAL


def test_live_fields_do_not_claim_a_restart():
    # Both are rebuilt on SettingsReloaded (#85), so the Settings screen must
    # not tell the admin to restart.
    for name in ("provider", "reconcile_interval_minutes"):
        extra = BillingSettings.model_fields[name].json_schema_extra
        assert "requires_restart" not in extra
    assert BillingSettings.model_fields["provider"].json_schema_extra["choices"] == list(
        c.PROVIDERS
    )


def _role_perms(role: str) -> set[str]:
    registry = PermissionRegistry()
    BillingModule().register_permissions(registry)
    return set(registry.get_permissions_for_roles([role], registry.role_map))


def test_owner_can_view_and_manage():
    perms = _role_perms(c.ROLE_TENANT_OWNER)
    assert grants(perms, c.PERM_VIEW)
    assert grants(perms, c.PERM_MANAGE)


def test_tenant_admin_can_only_view():
    perms = _role_perms(c.ROLE_TENANT_ADMIN)
    assert grants(perms, c.PERM_VIEW)
    assert not grants(perms, c.PERM_MANAGE)


def test_member_gets_nothing():
    assert not grants(_role_perms("tenant:member"), c.PERM_VIEW)


async def test_module_boots_with_state(app):
    services = getattr(app.state, c.PACKAGE)
    assert isinstance(services.settings, BillingSettings)


def test_every_page_constant_has_a_page_file():
    """``import.meta.glob`` names pages by path: a constant without its file
    renders a blank screen, and a stray file under pages/ registers a page."""
    pages_dir = Path(c.__file__).parents[1] / "pages"
    names = {
        value
        for name, value in vars(c).items()
        if name.startswith("_PAGE_") and isinstance(value, str)
    }
    files = {f"{c.MODULE_NAME}/{p.stem}" for p in pages_dir.glob("*.tsx")}
    assert names == files
