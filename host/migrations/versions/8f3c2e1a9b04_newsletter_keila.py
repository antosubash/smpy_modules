"""newsletter: add keila config table and suppression sync columns

Revision ID: 8f3c2e1a9b04
Revises: 37a5a0f0faab
Create Date: 2026-12-02 10:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8f3c2e1a9b04"
down_revision: str | None = "37a5a0f0faab"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "newsletter_keila_config",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("tenant_id", sa.String(length=50), nullable=False),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("base_url", sa.String(length=2048), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "api_key_enc", sa.String(length=2048), server_default=sa.text("''"), nullable=False
        ),
        sa.Column("sender_id", sa.String(length=64), server_default=sa.text("''"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_newsletter_keila_config")),
        sa.UniqueConstraint("tenant_id", name="uq_newsletter_keila_config_tenant"),
    )
    op.create_index(
        op.f("ix_newsletter_keila_config_tenant_id"),
        "newsletter_keila_config",
        ["tenant_id"],
        unique=False,
    )
    with op.batch_alter_table("newsletter_suppression", schema=None) as batch_op:
        batch_op.add_column(sa.Column("keila_contact_id", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("keila_synced_at", sa.DateTime(timezone=True), nullable=True)
        )
    with op.batch_alter_table("newsletter_send", schema=None) as batch_op:
        batch_op.alter_column(
            "record_uuid",
            existing_type=sa.String(length=32),
            type_=sa.String(length=64),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("newsletter_send", schema=None) as batch_op:
        batch_op.alter_column(
            "record_uuid",
            existing_type=sa.String(length=64),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
    with op.batch_alter_table("newsletter_suppression", schema=None) as batch_op:
        batch_op.drop_column("keila_synced_at")
        batch_op.drop_column("keila_contact_id")
    op.drop_index(
        op.f("ix_newsletter_keila_config_tenant_id"), table_name="newsletter_keila_config"
    )
    op.drop_table("newsletter_keila_config")
