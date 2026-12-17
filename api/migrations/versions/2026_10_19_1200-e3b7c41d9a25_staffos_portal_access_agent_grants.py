"""staffos portal-access: agent grants and their audit trail

Revision ID: e3b7c41d9a25
Revises: d5a8e21c6b94
Create Date: 2026-10-19 12:00:00.000000

Backs agent authorization by portal-access users and organizations (staffos.portal_access).

**One row per (agent, subject, permission key)**, so "which agents may this person preview" is a
plain EXISTS over indexed columns on every database Dify supports. Subjects are portal-access ids
(a Java Long, hence String(32)), not accounts: a grant can name somebody who has never signed in.

**Audit detail is text, not JSON**: it is written once, read by people, and never queried into.

Created on every deployment regardless of STAFFOS_PLATFORM_ENABLED, for the reason the managed
agents revisions record: the switch decides whether the endpoints answer, not whether the schema
exists.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "e3b7c41d9a25"
down_revision = "d5a8e21c6b94"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("agent_grants"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", sa.String(length=32), nullable=False),
        sa.Column("subject_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("include_descendants", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("permission_key", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", models.types.StringUUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_grant_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_id",
            "subject_type",
            "subject_id",
            "permission_key",
            name=staffos_db_name("agent_grant_unique"),
        ),
    )
    with op.batch_alter_table(staffos_db_name("agent_grants"), schema=None) as batch_op:
        # "Which agents does this person reach": by subject.
        batch_op.create_index(
            staffos_db_name("agent_grant_subject_idx"), ["tenant_id", "subject_type", "subject_id"], unique=False
        )
        # "Who may touch this agent": the access page and every per-agent check.
        batch_op.create_index(staffos_db_name("agent_grant_agent_idx"), ["tenant_id", "agent_id"], unique=False)

    op.create_table(
        staffos_db_name("authz_audits"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("actor_account_id", models.types.StringUUID(), nullable=False),
        sa.Column("actor_external_id", sa.String(length=32), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("detail", models.types.LongText(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("authz_audit_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("authz_audits"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("authz_audit_agent_idx"), ["tenant_id", "agent_id", "created_at"], unique=False
        )


def downgrade():
    with op.batch_alter_table(staffos_db_name("authz_audits"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("authz_audit_agent_idx"))

    op.drop_table(staffos_db_name("authz_audits"))

    with op.batch_alter_table(staffos_db_name("agent_grants"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("agent_grant_agent_idx"))
        batch_op.drop_index(staffos_db_name("agent_grant_subject_idx"))

    op.drop_table(staffos_db_name("agent_grants"))
