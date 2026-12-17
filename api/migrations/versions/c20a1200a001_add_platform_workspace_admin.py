"""持久化平台管理员身份，兼容已有部署的首个初始化账号。

Revision ID: c20a1200a001
Revises: e8c3a7f15b20, f8b6e2c4a901
"""

import sqlalchemy as sa
from alembic import op

revision = "c20a1200a001"
down_revision = ("e8c3a7f15b20", "f8b6e2c4a901")
branch_labels = None
depends_on = None


def upgrade():
    """新增独立平台权限；只为现有首个且仍为所有者的账号赋权，不动态递补。"""
    op.add_column("accounts", sa.Column("is_platform_admin", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(
        sa.text("""
        UPDATE accounts SET is_platform_admin = true
        WHERE id = (SELECT id FROM accounts ORDER BY created_at ASC, id ASC LIMIT 1)
          AND status = 'active'
          AND EXISTS (SELECT 1 FROM dify_setups)
          AND EXISTS (SELECT 1 FROM tenant_account_joins
                      WHERE tenant_account_joins.account_id = accounts.id AND role = 'owner')
    """)
    )


def downgrade():
    """回滚平台身份字段，不改变账号及成员角色。"""
    op.drop_column("accounts", "is_platform_admin")
