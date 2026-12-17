"""staffos operations overview, phase two: alert history, settings, per-model statistics

Revision ID: 3c9d5e7a1b42
Revises: 8b4e1f2a6c35
Create Date: 2026-10-30 16:00:00.000000

Three tables for the second phase of the operations overview (docs/staffos/ops-overview.md):

* ``staffos_ops_alerts`` -- each occurrence of an alert, with who acknowledged it, until when it
  is silenced and when it cleared. Starts empty; the first evaluation fills it.
* ``staffos_ops_settings`` -- per-workspace thresholds and notification choices. No row means
  every default, so there is nothing to seed.
* ``staffos_ops_model_hourly_stats`` -- calls per model per hour. Derived like the hourly stats
  of the previous revision; the next backfill fills it.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "3c9d5e7a1b42"
down_revision = "8b4e1f2a6c35"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("ops_model_hourly_stats"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("bucket_start", sa.DateTime(), nullable=False),
        sa.Column("provider", sa.String(length=255), nullable=False),
        sa.Column("model", sa.String(length=255), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("calls", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("latency_sum", sa.Float(), server_default="0", nullable=False),
        sa.Column("latency_hist", models.types.AdjustedJSON(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_model_hourly_stat_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "bucket_start",
            "provider",
            "model",
            "source",
            name=staffos_db_name("ops_model_hourly_stat_unique"),
        ),
    )
    with op.batch_alter_table(staffos_db_name("ops_model_hourly_stats"), schema=None) as batch_op:
        batch_op.create_index(staffos_db_name("ops_model_hourly_stat_bucket_idx"), ["bucket_start"], unique=False)

    op.create_table(
        staffos_db_name("ops_alerts"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("fingerprint", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("detail", models.types.AdjustedJSON(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("acknowledged_by", models.types.StringUUID(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column("silenced_until", sa.DateTime(), nullable=True),
        sa.Column("silenced_by", models.types.StringUUID(), nullable=True),
        sa.Column("notified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_alert_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("ops_alerts"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("ops_alert_tenant_fingerprint_idx"), ["tenant_id", "fingerprint"], unique=False
        )
        batch_op.create_index(
            staffos_db_name("ops_alert_tenant_resolved_idx"), ["tenant_id", "resolved_at"], unique=False
        )

    op.create_table(
        staffos_db_name("ops_settings"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("thresholds", models.types.AdjustedJSON(), nullable=True),
        sa.Column("notify_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("notify_min_severity", sa.String(length=16), server_default=sa.text("'critical'"), nullable=False),
        sa.Column("notify_recipients", models.types.AdjustedJSON(), nullable=True),
        sa.Column("updated_by", models.types.StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_settings_pkey")),
        sa.UniqueConstraint("tenant_id", name=staffos_db_name("ops_settings_tenant_unique")),
    )


def downgrade():
    op.drop_table(staffos_db_name("ops_settings"))
    with op.batch_alter_table(staffos_db_name("ops_alerts"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("ops_alert_tenant_resolved_idx"))
        batch_op.drop_index(staffos_db_name("ops_alert_tenant_fingerprint_idx"))
    op.drop_table(staffos_db_name("ops_alerts"))
    with op.batch_alter_table(staffos_db_name("ops_model_hourly_stats"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("ops_model_hourly_stat_bucket_idx"))
    op.drop_table(staffos_db_name("ops_model_hourly_stats"))
