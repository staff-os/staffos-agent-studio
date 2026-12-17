"""staffos: which portal user each web app visitor was

Revision ID: d7b3f1a9c264
Revises: c5e2a9d04b71
Create Date: 2026-10-24 18:00:00.000000

Written by the web app gate, read by the invocation log (staffos.invocations): upstream's end
users are anonymous, and this names the person behind each one.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "d7b3f1a9c264"
down_revision = "c5e2a9d04b71"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("end_user_identities"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("end_user_id", models.types.StringUUID(), nullable=False),
        sa.Column("external_user_id", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("end_user_identity_pkey")),
        sa.UniqueConstraint("end_user_id", name=staffos_db_name("end_user_identity_end_user_unique")),
    )
    with op.batch_alter_table(staffos_db_name("end_user_identities"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("end_user_identity_external_idx"), ["tenant_id", "external_user_id"], unique=False
        )


def downgrade():
    with op.batch_alter_table(staffos_db_name("end_user_identities"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("end_user_identity_external_idx"))
    op.drop_table(staffos_db_name("end_user_identities"))
