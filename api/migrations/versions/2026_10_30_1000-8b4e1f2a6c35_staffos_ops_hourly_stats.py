"""staffos operations overview: hourly run statistics

Revision ID: 8b4e1f2a6c35
Revises: d7b3f1a9c264
Create Date: 2026-10-30 10:00:00.000000

Backs the operations overview page (docs/staffos/ops-overview.md): workspace-wide trends, the
per-app and per-agent table, and the failure and latency alerts all read this table instead of
scanning ``messages`` and ``workflow_runs`` on every page load.

Derived data only. ``staffos.ops.rollup`` rebuilds any range of hours from the source tables, and
the first rollup after this revision backfills the last 30 days on its own, so there is nothing
to migrate into it and dropping it loses nothing.

Created on every deployment regardless of whether the surface is enabled, for the reason the
earlier staffos revisions record: a switch decides whether endpoints answer, not what the schema is.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "8b4e1f2a6c35"
down_revision = "d7b3f1a9c264"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("ops_hourly_stats"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("bucket_start", sa.DateTime(), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", models.types.StringUUID(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("runs", sa.Integer(), server_default="0", nullable=False),
        sa.Column("succeeded", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("stopped", sa.Integer(), server_default="0", nullable=False),
        sa.Column("paused", sa.Integer(), server_default="0", nullable=False),
        sa.Column("latency_sum", sa.Float(), server_default="0", nullable=False),
        sa.Column("latency_hist", models.types.AdjustedJSON(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_hourly_stat_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "bucket_start",
            "subject_type",
            "subject_id",
            "source",
            name=staffos_db_name("ops_hourly_stat_unique"),
        ),
    )
    with op.batch_alter_table(staffos_db_name("ops_hourly_stats"), schema=None) as batch_op:
        batch_op.create_index(staffos_db_name("ops_hourly_stat_bucket_idx"), ["bucket_start"], unique=False)


def downgrade():
    with op.batch_alter_table(staffos_db_name("ops_hourly_stats"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("ops_hourly_stat_bucket_idx"))
    op.drop_table(staffos_db_name("ops_hourly_stats"))
