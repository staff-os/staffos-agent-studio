"""staffos: the audit log

Revision ID: c5e2a9d04b71
Revises: 8a4f1c7d2e93
Create Date: 2026-10-24 14:00:00.000000

Who changed what in the console, every sign-in and sign-out, every web app visit turned away
(staffos.audit). Append-only: the only delete is the retention purge.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "c5e2a9d04b71"
down_revision = "8a4f1c7d2e93"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("audit_logs"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=True),
        sa.Column("event", sa.String(length=32), nullable=False),
        sa.Column("actor_account_id", models.types.StringUUID(), nullable=True),
        sa.Column("actor_name", sa.String(length=255), nullable=False),
        sa.Column("actor_email", sa.String(length=255), nullable=False),
        sa.Column("actor_external_id", sa.String(length=32), nullable=False),
        sa.Column("actor_external_name", sa.String(length=255), nullable=False),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("route", sa.String(length=255), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=False),
        sa.Column("detail", models.types.LongText(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("audit_log_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("audit_logs"), schema=None) as batch_op:
        batch_op.create_index(staffos_db_name("audit_log_tenant_idx"), ["tenant_id", "created_at"], unique=False)
        batch_op.create_index(staffos_db_name("audit_log_actor_idx"), ["actor_account_id", "created_at"], unique=False)
        batch_op.create_index(staffos_db_name("audit_log_created_idx"), ["created_at"], unique=False)


def downgrade():
    with op.batch_alter_table(staffos_db_name("audit_logs"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("audit_log_created_idx"))
        batch_op.drop_index(staffos_db_name("audit_log_actor_idx"))
        batch_op.drop_index(staffos_db_name("audit_log_tenant_idx"))
    op.drop_table(staffos_db_name("audit_logs"))
