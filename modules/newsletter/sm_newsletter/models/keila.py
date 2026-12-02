"""Per-tenant Keila integration configuration."""

from __future__ import annotations

from simple_module_db.models.mixins import AuditMixin, MultiTenantMixin
from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from sm_newsletter.core.constants import MAX_KEILA_BASE_URL, MAX_KEILA_ID_LEN
from sm_newsletter.models._base import Base


class KeilaConfig(Base, AuditMixin, MultiTenantMixin, table=True):  # ty: ignore[unsupported-base]
    """Per-organisation Keila instance settings and encrypted API key."""

    __tablename__ = "newsletter_keila_config"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_newsletter_keila_config_tenant"),)

    id: int | None = Field(default=None, primary_key=True)
    enabled: bool = Field(default=False, sa_column_kwargs={"nullable": False})
    base_url: str = Field(default="", max_length=MAX_KEILA_BASE_URL)
    api_key_enc: str = Field(default="", max_length=2048)
    sender_id: str = Field(default="", max_length=MAX_KEILA_ID_LEN)
