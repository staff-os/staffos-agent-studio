"""staffos managed agents: cron triggers and outbound webhooks

Revision ID: d5a8e21c6b94
Revises: c7f1a93e5d82
Create Date: 2026-09-16 18:00:00.000000

Backs P3.4 of docs/staffos/managed-agents-comparison.md: a session that starts without anybody
asking, and a way to be told when one finishes.

**Triggers are not rows in `workflow_schedule_plans`.** That table is keyed `(app_id, node_id)`
with a unique constraint and its poller dispatches workflow runs; filing a session schedule there
would mean putting a session's agent in a column named `app_id` and teaching an upstream poller
about a target it was not written for. The scheduling *infrastructure* is shared -- the same cron
dialect, the same `calculate_next_run_at`, the same claim-by-advancing pattern -- the table is
not. `next_run_at` is indexed because the poller's only query is "what is due".

`next_run_at` nullable is how a trigger is disabled: the switch lives inside the due time so a
disabled trigger cannot be picked up however else the query is wrong.

**Webhooks store a secret, not a digest**, because signing needs the key itself -- unlike an API
token, which is only ever compared. That is why minting one is an admin action on the console and
why no public-API token can register one.

Created on every deployment regardless of the feature switches, for the reason the previous three
revisions record: the switch decides whether the endpoints answer, not whether the schema exists.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "d5a8e21c6b94"
down_revision = "c7f1a93e5d82"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("managed_triggers"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_config_version_id", models.types.StringUUID(), nullable=True),
        sa.Column("environment_id", models.types.StringUUID(), nullable=True),
        sa.Column("cron_expression", sa.String(length=255), nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("events", models.types.AdjustedJSON(), nullable=False),
        sa.Column("budget", models.types.AdjustedJSON(), nullable=True),
        sa.Column("metadata", models.types.AdjustedJSON(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_session_id", models.types.StringUUID(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_trigger_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_triggers"), schema=None) as batch_op:
        # The poller's only query: due triggers, most overdue first.
        batch_op.create_index(staffos_db_name("managed_trigger_due_idx"), ["next_run_at"], unique=False)
        batch_op.create_index(staffos_db_name("managed_trigger_tenant_idx"), ["tenant_id", "created_at"], unique=False)

    op.create_table(
        staffos_db_name("managed_webhooks"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("secret", sa.String(length=128), nullable=False),
        sa.Column("event_types", models.types.AdjustedJSON(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_delivered_at", sa.DateTime(), nullable=True),
        sa.Column("last_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_webhook_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_webhooks"), schema=None) as batch_op:
        batch_op.create_index(staffos_db_name("managed_webhook_tenant_idx"), ["tenant_id", "created_at"], unique=False)


def downgrade():
    with op.batch_alter_table(staffos_db_name("managed_webhooks"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("managed_webhook_tenant_idx"))

    op.drop_table(staffos_db_name("managed_webhooks"))

    with op.batch_alter_table(staffos_db_name("managed_triggers"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("managed_trigger_tenant_idx"))
        batch_op.drop_index(staffos_db_name("managed_trigger_due_idx"))

    op.drop_table(staffos_db_name("managed_triggers"))
