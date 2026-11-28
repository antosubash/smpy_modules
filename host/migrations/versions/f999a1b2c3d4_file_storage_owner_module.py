"""file_storage: per-module file access policies (#999).

Revision ID: f999a1b2c3d4
Revises: d1847b1d68bb
"""

import sqlalchemy as sa
from alembic import op

revision = "f999a1b2c3d4"
down_revision = "d1847b1d68bb"
branch_labels = None
depends_on = None

_TABLE = "file_storage_stored_file"
_INDEX = "ix_file_storage_stored_file_tenant_browse"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("owner_module", sa.String(128), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        # SQLite batch reflection loses the index's descending sort order.
        batch.drop_index(_INDEX)
        batch.drop_column("owner_module")
    op.create_index(
        _INDEX, _TABLE, ["tenant_id", "is_deleted", sa.desc(sa.column("created_at")), "id"]
    )
