"""按身份来源隔离门户授权，保留旧数据并避免同号身份继承授权。

Revision ID: 7ec7e9ab6230
Revises: d4a91c7e3b52
"""

import sqlalchemy as sa
from alembic import op

from staffos.db_names import staffos_db_name

revision = "7ec7e9ab6230"
down_revision = "d4a91c7e3b52"
branch_labels = None
depends_on = None

_TABLE = staffos_db_name("resource_grants")
_UNIQUE = staffos_db_name("resource_grant_unique")
_SUBJECT = ("tenant_id", "resource_type", "resource_id", "subject_type", "subject_id")


def upgrade() -> None:
    """保留旧授权。曾用旧门户且无法确认来源的授权等待在 StaffOS 中重新确认。"""
    op.add_column(_TABLE, sa.Column("subject_provider", sa.String(16), nullable=False, server_default="staffos"))
    grants = sa.table(_TABLE, sa.column("subject_provider"))
    accounts = sa.table("account_integrates", sa.column("provider"))
    # Bindings other than the current portal or Dify's built-in providers may own historical grants.
    legacy_installation = sa.exists(
        sa.select(1).select_from(accounts).where(accounts.c.provider.not_in(("staffos", "github", "google")))
    )
    op.execute(grants.update().where(legacy_installation).values(subject_provider="unverified"))
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_constraint(_UNIQUE, type_="unique")
        batch.create_unique_constraint(_UNIQUE, (*_SUBJECT, "subject_provider"))


def downgrade() -> None:
    """仅在授权主体键仍唯一时恢复旧表约束，不合并或删除授权记录。"""
    grants = sa.table(_TABLE, *(sa.column(name) for name in _SUBJECT))
    overlapping_subjects = sa.select(1).select_from(grants).group_by(*grants.c).having(sa.func.count() > 1).limit(1)
    if op.get_bind().scalar(overlapping_subjects) is not None:
        raise RuntimeError("Cannot downgrade portal grants with overlapping identities")
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_constraint(_UNIQUE, type_="unique")
        batch.create_unique_constraint(_UNIQUE, _SUBJECT)
        batch.drop_column("subject_provider")
