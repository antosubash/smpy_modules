"""file_storage: store owner_module on resumable upload sessions (#1285).

Revision ID: c2d8f4a91e30
Revises: b1153e9c7b62 (file_storage@head on the shared trunk)
"""

import sqlalchemy as sa
from alembic import op

revision = "c2d8f4a91e30"
down_revision = "b1153e9c7b62"
branch_labels = None
depends_on = None

_TABLE = "file_storage_upload_session"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("owner_module", sa.String(128), nullable=True))


def downgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError(
            "Offline downgrade of c2d8f4a91e30 is not supported; run online to verify "
            "no active upload sessions have owner_module set."
        )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(f"LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE"))
    active_tagged = bind.execute(
        sa.text(
            "SELECT count(*) FROM file_storage_upload_session "
            "WHERE status = 'active' AND owner_module IS NOT NULL"
        )
    ).scalar_one()
    if active_tagged:
        raise RuntimeError(
            f"Cannot downgrade while {active_tagged} active upload session(s) have "
            "owner_module set; complete or abort them first."
        )
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column("owner_module")
