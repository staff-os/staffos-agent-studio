"""staffos resource migration: tasks, task logs and the lineage map

Revision ID: 7c2e9a4b1d63
Revises: 4d61eae94930
Create Date: 2026-10-22 10:00:00.000000

Backs the resource migration page (docs/staffos/resource-migration.md): exporting apps, agents
and skills with everything they depend on into one package, and importing that package into
another environment with a conflict strategy per resource.

Tasks run on a worker, so the task row and its log are the only place the console can read
progress from, and the only record left once the run is over. The lineage map records which
resource here a resource from another workspace became, so importing a newer package of the same
resources updates them instead of creating them again.

Created on every deployment regardless of whether the surface is enabled, for the reason the
earlier staffos revisions record: a switch decides whether endpoints answer, not what the schema is.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "7c2e9a4b1d63"
down_revision = "4d61eae94930"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("migration_tasks"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("created_by", models.types.StringUUID(), nullable=True),
        sa.Column("options", models.types.AdjustedJSON(), nullable=True),
        sa.Column("plan", models.types.AdjustedJSON(), nullable=True),
        sa.Column("summary", models.types.AdjustedJSON(), nullable=True),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("package_key", sa.String(length=512), nullable=True),
        sa.Column("package_name", sa.String(length=255), nullable=True),
        sa.Column("package_size", sa.BigInteger(), nullable=True),
        sa.Column("backup_key", sa.String(length=512), nullable=True),
        sa.Column("backup_size", sa.BigInteger(), nullable=True),
        sa.Column("error", models.types.LongText(), nullable=True),
        sa.Column("log_seq", sa.Integer(), server_default="0", nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_task_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("migration_tasks"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("migration_task_tenant_created_idx"), ["tenant_id", "created_at"], unique=False
        )

    op.create_table(
        staffos_db_name("migration_task_logs"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("task_id", models.types.StringUUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("message", models.types.LongText(), nullable=False),
        sa.Column("resource_key", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_task_log_pkey")),
        sa.UniqueConstraint("task_id", "seq", name=staffos_db_name("migration_task_log_seq_unique")),
    )

    op.create_table(
        staffos_db_name("migration_resource_maps"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("source_tenant_id", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("last_task_id", models.types.StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_resource_map_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_type",
            "source_tenant_id",
            "source_id",
            name=staffos_db_name("migration_resource_map_unique"),
        ),
    )


def downgrade():
    op.drop_table(staffos_db_name("migration_resource_maps"))
    op.drop_table(staffos_db_name("migration_task_logs"))
    with op.batch_alter_table(staffos_db_name("migration_tasks"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("migration_task_tenant_created_idx"))
    op.drop_table(staffos_db_name("migration_tasks"))
