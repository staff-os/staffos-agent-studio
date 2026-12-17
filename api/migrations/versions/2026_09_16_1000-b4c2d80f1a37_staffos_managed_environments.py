"""staffos managed agents: sandbox environments

Revision ID: b4c2d80f1a37
Revises: a1e7c4d90b21
Create Date: 2026-09-16 10:00:00.000000

Backs the Environment resource from docs/staffos/managed-agents-comparison.md §5.3 -- a reusable
sandbox template a session can be created against, so two tenants can want different images and
different dependencies inside one deployment without an operator editing compose between them.

`config` is a JSON document rather than columns, and that is not laziness. The vocabulary is
Claude Managed Agents' (type / image / setup_script / networking / resources) and it will grow;
columns would mean a migration per field on a document nothing joins against or filters by. What
matters is that it stays *structured* -- §5.6 keeps a per-environment network as the upgrade path
for egress enforcement, and that upgrade only stays cheap while allowed_hosts is still a list of
hosts instead of a rendered ACL.

Created on every deployment regardless of STAFFOS_MANAGED_AGENTS_ENABLED, for the reason the
previous revision records: the switch decides whether the endpoints answer, not whether the
schema exists.

`staffos_managed_sessions.environment_id` already exists and stays nullable with no foreign key
to here -- a session outlives the environment it ran on, and the reference has to keep resolving
as a record of what it ran on even after the environment is retired.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "b4c2d80f1a37"
down_revision = "a1e7c4d90b21"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("managed_environments"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("config", models.types.AdjustedJSON(), nullable=False),
        sa.Column("metadata", models.types.AdjustedJSON(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_environment_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_environments"), schema=None) as batch_op:
        # Listing is always tenant-scoped and newest-first; nothing reads environments globally.
        batch_op.create_index(
            staffos_db_name("managed_environment_tenant_idx"), ["tenant_id", "created_at"], unique=False
        )


def downgrade():
    with op.batch_alter_table(staffos_db_name("managed_environments"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("managed_environment_tenant_idx"))
    op.drop_table(staffos_db_name("managed_environments"))
