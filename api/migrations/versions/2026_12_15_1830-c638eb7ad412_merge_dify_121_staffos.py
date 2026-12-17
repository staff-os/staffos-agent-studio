"""合并 Dify 1.21.0 与 StaffOS 的迁移链。

Revision ID: c638eb7ad412
Revises: b7e4c9a21f58, 7ec7e9ab6230
"""

revision = "c638eb7ad412"
down_revision = ("b7e4c9a21f58", "7ec7e9ab6230")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """两个父版本完成各自的迁移后，记录合并版本。"""


def downgrade() -> None:
    """回到两个父版本，数据库对象由各自的迁移管理。"""
