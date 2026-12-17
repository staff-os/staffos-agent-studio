"""staffos managed agents: sessions, event history and turn ledger

Revision ID: a1e7c4d90b21
Revises: c3f1a9b2e6d4
Create Date: 2026-09-15 10:00:00.000000

Backs the Managed Agents surface described in docs/staffos/managed-agents-comparison.md §5.2.

Three tables, and the split matters:

    staffos_managed_sessions        the state machine and what the session owns
    staffos_managed_session_events  append-only history, cursored by (session_id, seq)
    staffos_managed_session_turns   durable mirror of queued work, for recovery and forensics

These are created on every deployment, including ones where STAFFOS_MANAGED_AGENTS_ENABLED is
off. That is deliberate: the switch decides whether the endpoints answer, not whether the schema
exists. Tying schema to a feature flag makes `alembic autogenerate`, run from a machine where
the flag happens to be off, propose dropping the tables.

No foreign keys to upstream tables. Sessions reference agents by id and outlive an agent that is
archived; the events are an audit trail and must survive whatever happens to the rows they point
at. This matches how `agent_workspace_bindings` treats its own references upstream.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "a1e7c4d90b21"
down_revision = "c3f1a9b2e6d4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("managed_sessions"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_config_version_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_config_version_kind", sa.String(length=32), nullable=False),
        sa.Column("environment_id", models.types.StringUUID(), nullable=True),
        sa.Column("binding_id", models.types.StringUUID(), nullable=True),
        sa.Column("backend_binding_ref", sa.String(length=255), nullable=True),
        sa.Column("backend_workspace_ref", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="idle", nullable=False),
        sa.Column("stop_reason", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("metadata", models.types.AdjustedJSON(), nullable=True),
        sa.Column("budget", models.types.AdjustedJSON(), nullable=True),
        sa.Column("usage", models.types.AdjustedJSON(), nullable=True),
        sa.Column("event_seq", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("last_snapshot", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_sessions"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("managed_session_tenant_status_idx"), ["tenant_id", "status"], unique=False
        )
        batch_op.create_index(
            staffos_db_name("managed_session_tenant_agent_idx"), ["tenant_id", "agent_id"], unique=False
        )
        batch_op.create_index(
            staffos_db_name("managed_session_tenant_created_idx"), ["tenant_id", "created_at"], unique=False
        )
        # The gateway's orphan check arrives with a batch of sandbox ids and no tenant.
        batch_op.create_index(staffos_db_name("managed_session_binding_ref_idx"), ["backend_binding_ref"], unique=False)
        batch_op.create_index(
            staffos_db_name("managed_session_workspace_ref_idx"), ["backend_workspace_ref"], unique=False
        )

    op.create_table(
        staffos_db_name("managed_session_events"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("session_id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=True),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("data", models.types.AdjustedJSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_event_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_session_events"), schema=None) as batch_op:
        # Unique, not merely indexed: the cursor contract is that one seq names one event, and a
        # duplicate would make a paging client skip whichever row it did not get.
        batch_op.create_index(staffos_db_name("managed_session_event_cursor_idx"), ["session_id", "seq"], unique=True)
        batch_op.create_index(staffos_db_name("managed_session_event_run_idx"), ["session_id", "run_id"], unique=False)

    op.create_table(
        staffos_db_name("managed_session_turns"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("session_id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("state", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("run_id", sa.String(length=255), nullable=True),
        sa.Column("lease_owner", sa.String(length=255), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_turn_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_session_turns"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("managed_session_turn_session_idx"), ["session_id", "created_at"], unique=False
        )
        # Drives the stuck-turn sweep, which scans by state and lease expiry, never by session.
        batch_op.create_index(
            staffos_db_name("managed_session_turn_state_idx"), ["state", "lease_expires_at"], unique=False
        )


def downgrade():
    op.drop_table(staffos_db_name("managed_session_turns"))
    op.drop_table(staffos_db_name("managed_session_events"))
    op.drop_table(staffos_db_name("managed_sessions"))
