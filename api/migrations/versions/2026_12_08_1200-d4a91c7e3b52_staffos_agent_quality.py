"""staffos agent quality: case sets, repeated evaluation runs, per-Agent run limits

Revision ID: d4a91c7e3b52
Revises: c20a1200a001
Create Date: 2026-12-08 12:00:00.000000

Backs Agent quality (docs/staffos/agent-quality.md). Upstream's Evaluation keeps no dataset of its
own and runs each file once; these tables hold an Agent's case set, the map from a repeated run's
expanded rows back to its cases, and the limits an Agent's turns are held to.

Created on every deployment regardless of whether the features are enabled, for the reason the
earlier staffos revisions record: a switch decides whether endpoints answer, not what the schema is.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "d4a91c7e3b52"
down_revision = "c20a1200a001"
branch_labels = None
depends_on = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    ]


def upgrade():
    op.create_table(
        staffos_db_name("agent_eval_cases"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("query", models.types.LongText(), nullable=False),
        sa.Column("expected_output", models.types.LongText(), nullable=True),
        sa.Column("success_criteria", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("source_ref", sa.String(length=255), nullable=True),
        sa.Column("created_by", models.types.StringUUID(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_eval_case_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("agent_eval_cases"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("agent_eval_case_agent_idx"), ["tenant_id", "agent_id", "created_at"], unique=False
        )

    op.create_table(
        staffos_db_name("agent_eval_run_groups"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("evaluation_run_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_config_snapshot_id", models.types.StringUUID(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("repeats", sa.Integer(), nullable=False),
        sa.Column("dataset_source", sa.String(length=16), nullable=False),
        sa.Column("dataset_digest", sa.String(length=64), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("index_map", sa.JSON(), nullable=False),
        sa.Column("case_labels", sa.JSON(), nullable=False),
        sa.Column("assertions", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("created_by", models.types.StringUUID(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_eval_run_group_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("agent_eval_run_groups"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("agent_eval_run_group_agent_idx"), ["tenant_id", "agent_id", "created_at"], unique=False
        )
        batch_op.create_index(staffos_db_name("agent_eval_run_group_run_idx"), ["evaluation_run_id"], unique=False)

    op.create_table(
        staffos_db_name("agent_limits"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("max_steps", sa.Integer(), nullable=True),
        sa.Column("max_tool_calls", sa.Integer(), nullable=True),
        sa.Column("max_total_tokens", sa.Integer(), nullable=True),
        sa.Column("max_duration_seconds", sa.Integer(), nullable=True),
        sa.Column("updated_by", models.types.StringUUID(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_limits_pkey")),
        sa.UniqueConstraint("tenant_id", "agent_id", name=staffos_db_name("agent_limits_agent_unique")),
    )


def downgrade():
    op.drop_table(staffos_db_name("agent_limits"))
    with op.batch_alter_table(staffos_db_name("agent_eval_run_groups"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("agent_eval_run_group_run_idx"))
        batch_op.drop_index(staffos_db_name("agent_eval_run_group_agent_idx"))
    op.drop_table(staffos_db_name("agent_eval_run_groups"))
    with op.batch_alter_table(staffos_db_name("agent_eval_cases"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("agent_eval_case_agent_idx"))
    op.drop_table(staffos_db_name("agent_eval_cases"))
