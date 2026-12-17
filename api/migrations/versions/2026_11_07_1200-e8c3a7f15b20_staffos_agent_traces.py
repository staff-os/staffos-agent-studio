"""staffos agent traces: every collected Agent run's execution tree, kept locally

Revision ID: e8c3a7f15b20
Revises: b7d41e9c2a58
Create Date: 2026-11-07 12:00:00.000000

Backs local Agent traces (docs/staffos/agent-traces.md). Upstream's trace collection assembles
one tree per Agent run and only ever sends it to an external provider; its own tables are a
seven-day delivery inbox. This table keeps the tree -- every model request and tool call, with
timing and tokens -- in the deployment's database, one row per upstream application trace run,
with the totals the console lists already worked out.

Created on every deployment regardless of whether local traces are enabled, for the reason the
earlier staffos revisions record: a switch decides whether endpoints answer, not what the schema is.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "e8c3a7f15b20"
down_revision = "b7d41e9c2a58"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("agent_traces"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=True),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_id", models.types.StringUUID(), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("trace_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("span_count", sa.Integer(), nullable=False),
        sa.Column("llm_calls", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("tool_errors", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("total_price", sa.Numeric(precision=18, scale=7), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=True),
        sa.Column("content_captured", sa.Boolean(), nullable=False),
        sa.Column("spans", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_trace_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("agent_traces"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("agent_trace_app_idx"), ["tenant_id", "app_id", "started_at"], unique=False
        )
        batch_op.create_index(
            staffos_db_name("agent_trace_source_idx"), ["tenant_id", "source_kind", "source_id"], unique=False
        )
        batch_op.create_index(staffos_db_name("agent_trace_retention_idx"), ["created_at"], unique=False)


def downgrade():
    with op.batch_alter_table(staffos_db_name("agent_traces"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("agent_trace_retention_idx"))
        batch_op.drop_index(staffos_db_name("agent_trace_source_idx"))
        batch_op.drop_index(staffos_db_name("agent_trace_app_idx"))
    op.drop_table(staffos_db_name("agent_traces"))
