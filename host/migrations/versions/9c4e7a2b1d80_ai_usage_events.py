"""ai usage events

Revision ID: 9c4e7a2b1d80
Revises: fdf54f5adbb9
Create Date: 2026-12-02 22:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c4e7a2b1d80"
down_revision: str | None = "fdf54f5adbb9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_usage_events",
        sa.Column("tenant_id", sa.String(length=50), nullable=False),
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("billing_subject", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_events")),
    )
    op.create_index(
        op.f("ix_ai_usage_events_created_at"), "ai_usage_events", ["created_at"], unique=False
    )
    op.create_index(
        "ix_ai_usage_events_tenant_created",
        "ai_usage_events",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ai_usage_events_tenant_id"), "ai_usage_events", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_ai_usage_events_tenant_source_created",
        "ai_usage_events",
        ["tenant_id", "source", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_ai_usage_events_tenant_source_created", table_name="ai_usage_events")
    op.drop_index(op.f("ix_ai_usage_events_tenant_id"), table_name="ai_usage_events")
    op.drop_index("ix_ai_usage_events_tenant_created", table_name="ai_usage_events")
    op.drop_index(op.f("ix_ai_usage_events_created_at"), table_name="ai_usage_events")
    op.drop_table("ai_usage_events")
