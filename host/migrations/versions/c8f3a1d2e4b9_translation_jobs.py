"""pagebuilder and news translation jobs

Revision ID: c8f3a1d2e4b9
Revises: 9c4e7a2b1d80
Create Date: 2026-12-03 03:26:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f3a1d2e4b9"
down_revision: str | None = "9c4e7a2b1d80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pagebuilder_translation_jobs",
        sa.Column("tenant_id", sa.String(length=50), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("page_id", sa.Integer(), nullable=False),
        sa.Column("source_page_id", sa.Integer(), nullable=True),
        sa.Column("source_locale", sa.String(length=20), nullable=True),
        sa.Column("target_locale", sa.String(length=20), nullable=False),
        sa.Column("billing_subject", sa.String(length=128), nullable=False),
        sa.Column("expected_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_chunks", sa.Integer(), nullable=False),
        sa.Column("completed_chunks", sa.Integer(), nullable=False),
        sa.Column("chunks_payload", sa.JSON(), nullable=False),
        sa.Column("translated_chunks", sa.JSON(), nullable=False),
        sa.Column("base_snapshot", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.String(length=500), nullable=True),
        sa.Column("model_name", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pagebuilder_pages.id"],
            name=op.f("fk_pagebuilder_translation_jobs_page_id_pagebuilder_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_page_id"],
            ["pagebuilder_pages.id"],
            name=op.f("fk_pagebuilder_translation_jobs_source_page_id_pagebuilder_pages"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pagebuilder_translation_jobs")),
    )
    op.create_index(
        op.f("ix_pagebuilder_translation_jobs_page_id"),
        "pagebuilder_translation_jobs",
        ["page_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_pagebuilder_translation_jobs_status"),
        "pagebuilder_translation_jobs",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_pagebuilder_translation_jobs_tenant_id"),
        "pagebuilder_translation_jobs",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_pagebuilder_translation_jobs_tenant_page",
        "pagebuilder_translation_jobs",
        ["tenant_id", "page_id"],
        unique=False,
    )

    op.create_table(
        "news_translation_jobs",
        sa.Column("tenant_id", sa.String(length=50), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=255), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("article_id", sa.Integer(), nullable=False),
        sa.Column("source_article_id", sa.Integer(), nullable=True),
        sa.Column("source_locale", sa.String(length=20), nullable=True),
        sa.Column("target_locale", sa.String(length=20), nullable=False),
        sa.Column("billing_subject", sa.String(length=128), nullable=False),
        sa.Column("expected_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_chunks", sa.Integer(), nullable=False),
        sa.Column("completed_chunks", sa.Integer(), nullable=False),
        sa.Column("chunks_payload", sa.JSON(), nullable=False),
        sa.Column("translated_chunks", sa.JSON(), nullable=False),
        sa.Column("base_snapshot", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.String(length=500), nullable=True),
        sa.Column("model_name", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["news_articles.id"],
            name=op.f("fk_news_translation_jobs_article_id_news_articles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_article_id"],
            ["news_articles.id"],
            name=op.f("fk_news_translation_jobs_source_article_id_news_articles"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_translation_jobs")),
    )
    op.create_index(
        op.f("ix_news_translation_jobs_article_id"),
        "news_translation_jobs",
        ["article_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_news_translation_jobs_status"),
        "news_translation_jobs",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_news_translation_jobs_tenant_id"),
        "news_translation_jobs",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_news_translation_jobs_tenant_article",
        "news_translation_jobs",
        ["tenant_id", "article_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_news_translation_jobs_tenant_article", table_name="news_translation_jobs")
    op.drop_index(op.f("ix_news_translation_jobs_tenant_id"), table_name="news_translation_jobs")
    op.drop_index(op.f("ix_news_translation_jobs_status"), table_name="news_translation_jobs")
    op.drop_index(op.f("ix_news_translation_jobs_article_id"), table_name="news_translation_jobs")
    op.drop_table("news_translation_jobs")

    op.drop_index(
        "ix_pagebuilder_translation_jobs_tenant_page",
        table_name="pagebuilder_translation_jobs",
    )
    op.drop_index(
        op.f("ix_pagebuilder_translation_jobs_tenant_id"),
        table_name="pagebuilder_translation_jobs",
    )
    op.drop_index(
        op.f("ix_pagebuilder_translation_jobs_status"),
        table_name="pagebuilder_translation_jobs",
    )
    op.drop_index(
        op.f("ix_pagebuilder_translation_jobs_page_id"),
        table_name="pagebuilder_translation_jobs",
    )
    op.drop_table("pagebuilder_translation_jobs")
