"""users: issuer-scoped OAuth accounts and nullable user email (#1222, #1278).

Revision ID: d3e9a5b7c124
Revises: c2d8f4a91e30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from users.core.constants import OAUTH_IDENTITY_CONSTRAINT_NAME

revision: str = "d3e9a5b7c124"
down_revision: str | None = "c2d8f4a91e30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_USER_TABLE = "users_user"
_OAUTH_TABLE = "users_oauth_account"
_EMAIL_LOWER_INDEX = "ix_users_user_email_lower"


def upgrade() -> None:
    with op.batch_alter_table(_OAUTH_TABLE) as batch:
        batch.add_column(
            sa.Column("issuer", sa.String(length=512), nullable=False, server_default="")
        )
        batch.create_index(op.f("ix_users_oauth_account_issuer"), ["issuer"], unique=False)
        batch.alter_column("account_email", existing_type=sa.String(length=320), nullable=True)
        batch.drop_constraint(OAUTH_IDENTITY_CONSTRAINT_NAME, type_="unique")
        batch.create_unique_constraint(
            OAUTH_IDENTITY_CONSTRAINT_NAME, ["oauth_name", "issuer", "account_id"]
        )

    op.drop_index(_EMAIL_LOWER_INDEX, table_name=_USER_TABLE, if_exists=True)
    op.drop_index(op.f("ix_users_user_email"), table_name=_USER_TABLE, if_exists=True)
    with op.batch_alter_table(_USER_TABLE) as batch:
        batch.alter_column("email", existing_type=sa.String(length=320), nullable=True)
    op.create_index(op.f("ix_users_user_email"), _USER_TABLE, ["email"], unique=False)
    op.create_index(
        _EMAIL_LOWER_INDEX,
        _USER_TABLE,
        [sa.text("lower(email)")],
        unique=True,
        sqlite_where=sa.text("email IS NOT NULL"),
        postgresql_where=sa.text("email IS NOT NULL"),
    )


def downgrade() -> None:
    if not op.get_context().as_sql:
        bind = op.get_bind()
        null_emails = bind.execute(
            sa.text(f"SELECT count(*) FROM {_USER_TABLE} WHERE email IS NULL")
        ).scalar_one()
        if null_emails:
            raise RuntimeError(
                f"Cannot downgrade d3e9a5b7c124 while {null_emails} user(s) have NULL email."
            )
        null_oauth_emails = bind.execute(
            sa.text(f"SELECT count(*) FROM {_OAUTH_TABLE} WHERE account_email IS NULL")
        ).scalar_one()
        if null_oauth_emails:
            raise RuntimeError(
                f"Cannot downgrade d3e9a5b7c124 while {null_oauth_emails} OAuth link(s) "
                "have NULL account_email."
            )
        dup_oauth = bind.execute(
            sa.text(
                f"SELECT count(*) FROM (SELECT oauth_name, account_id FROM {_OAUTH_TABLE} "
                "GROUP BY oauth_name, account_id HAVING count(*) > 1) AS dups"
            )
        ).scalar_one()
        if dup_oauth:
            raise RuntimeError(
                f"Cannot downgrade d3e9a5b7c124 while {dup_oauth} (oauth_name, account_id) "
                "identity collision(s) span multiple issuers."
            )
        bound_issuers = bind.execute(
            sa.text(f"SELECT count(*) FROM {_OAUTH_TABLE} WHERE issuer != ''")
        ).scalar_one()
        if bound_issuers:
            raise RuntimeError(
                f"Cannot downgrade d3e9a5b7c124 while {bound_issuers} OAuth link(s) "
                "carry issuer bindings."
            )

    op.drop_index(_EMAIL_LOWER_INDEX, table_name=_USER_TABLE, if_exists=True)
    op.drop_index(op.f("ix_users_user_email"), table_name=_USER_TABLE, if_exists=True)
    with op.batch_alter_table(_USER_TABLE) as batch:
        batch.alter_column("email", existing_type=sa.String(length=320), nullable=False)
    op.create_index(op.f("ix_users_user_email"), _USER_TABLE, ["email"], unique=True)
    op.create_index(_EMAIL_LOWER_INDEX, _USER_TABLE, [sa.text("lower(email)")], unique=True)

    with op.batch_alter_table(_OAUTH_TABLE) as batch:
        batch.drop_constraint(OAUTH_IDENTITY_CONSTRAINT_NAME, type_="unique")
        batch.create_unique_constraint(OAUTH_IDENTITY_CONSTRAINT_NAME, ["oauth_name", "account_id"])
        batch.alter_column("account_email", existing_type=sa.String(length=320), nullable=False)
        batch.drop_index(op.f("ix_users_oauth_account_issuer"))
        batch.drop_column("issuer")
