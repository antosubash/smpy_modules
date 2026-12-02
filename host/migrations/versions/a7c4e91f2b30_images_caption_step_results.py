"""images caption step results

Allows built-in reviewable AI pipeline steps (starting with ``caption``) to
store their reviewable results in ``images_prompt_result`` with ``step`` set
and ``prompt_id`` null, enforced by ``ck_images_prompt_result_source`` and a
partial unique index on ``(step, image_id)``.

Revision ID: a7c4e91f2b30
Revises: 9c4e7a2b1d80
Create Date: 2026-12-02 23:36:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c4e91f2b30"
down_revision: str | None = "9c4e7a2b1d80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("images_prompt_result") as batch:
        batch.alter_column("prompt_id", existing_type=sa.Uuid(), nullable=True)
        batch.add_column(sa.Column("step", sa.String(length=100), nullable=True))
        batch.create_check_constraint(
            "ck_images_prompt_result_source",
            "(prompt_id IS NOT NULL AND step IS NULL) OR (prompt_id IS NULL AND step IS NOT NULL)",
        )
    op.create_index(
        "uq_images_prompt_result_step_image",
        "images_prompt_result",
        ["step", "image_id"],
        unique=True,
        sqlite_where=sa.text("step IS NOT NULL"),
        postgresql_where=sa.text("step IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM images_prompt_result WHERE prompt_id IS NULL"))
    op.drop_index("uq_images_prompt_result_step_image", table_name="images_prompt_result")
    with op.batch_alter_table("images_prompt_result") as batch:
        batch.drop_constraint("ck_images_prompt_result_source", type_="check")
        batch.drop_column("step")
        batch.alter_column("prompt_id", existing_type=sa.Uuid(), nullable=False)
