"""staffos portal-access: grants on apps, agents and skills, as view/edit levels

Revision ID: 4d61eae94930
Revises: e3b7c41d9a25
Create Date: 2026-10-20 10:00:00.000000

Data permissions by portal-access users and organizations now cover Apps and Skills as well as
Agents, and a grant is a level -- ``view`` or ``edit`` -- rather than a set of permission keys
(staffos.portal_access.models). The agent-only tables are replaced by resource-typed ones.

Existing agent grants carry over, one row per subject: a subject that held any key beyond what
``view`` stands for becomes ``edit``, everyone else ``view``. Audit rows carry over unchanged,
typed ``agent``. Downgrading turns levels back into the keys they stand for and keeps agent grants
only; grants on Apps and Skills have nowhere to go in the old schema and are dropped.
"""

from uuid import uuid4

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "4d61eae94930"
down_revision = "e3b7c41d9a25"
branch_labels = None
depends_on = None

# What ``view`` stands for on an agent (staffos.portal_access.policy.AGENT_LEVEL_KEYS); kept literal
# here, as a migration must not follow later edits to application code.
_AGENT_VIEW_KEYS = (
    "agent.acl.preview",
    "agent.acl.access_point_view",
    "agent.acl.test_and_run",
    "agent.acl.monitor",
)
_AGENT_EDIT_KEYS = (
    *_AGENT_VIEW_KEYS,
    "agent.acl.edit",
    "agent.acl.release_and_version",
    "agent.acl.access_point_manage",
    "agent.acl.log_manage",
    "agent.acl.import_export_dsl",
)

_new_grants = sa.table(
    staffos_db_name("resource_grants"),
    sa.column("id", sa.String),
    sa.column("tenant_id", sa.String),
    sa.column("resource_type", sa.String),
    sa.column("resource_id", sa.String),
    sa.column("subject_type", sa.String),
    sa.column("subject_id", sa.String),
    sa.column("subject_name", sa.String),
    sa.column("include_descendants", sa.Boolean),
    sa.column("level", sa.String),
    sa.column("expires_at", sa.DateTime),
    sa.column("created_by", sa.String),
    sa.column("created_at", sa.DateTime),
    sa.column("updated_at", sa.DateTime),
)
_old_grants = sa.table(
    staffos_db_name("agent_grants"),
    sa.column("id", sa.String),
    sa.column("tenant_id", sa.String),
    sa.column("agent_id", sa.String),
    sa.column("subject_type", sa.String),
    sa.column("subject_id", sa.String),
    sa.column("subject_name", sa.String),
    sa.column("include_descendants", sa.Boolean),
    sa.column("permission_key", sa.String),
    sa.column("expires_at", sa.DateTime),
    sa.column("created_by", sa.String),
    sa.column("created_at", sa.DateTime),
    sa.column("updated_at", sa.DateTime),
)
_AUDIT_COLUMNS = ("id", "tenant_id", "actor_account_id", "actor_external_id", "event", "detail")
_new_audits = sa.table(
    staffos_db_name("resource_grant_audits"),
    *(sa.column(name, sa.String) for name in _AUDIT_COLUMNS),
    sa.column("resource_type", sa.String),
    sa.column("resource_id", sa.String),
    sa.column("created_at", sa.DateTime),
    sa.column("updated_at", sa.DateTime),
)
_old_audits = sa.table(
    staffos_db_name("authz_audits"),
    *(sa.column(name, sa.String) for name in _AUDIT_COLUMNS),
    sa.column("agent_id", sa.String),
    sa.column("created_at", sa.DateTime),
    sa.column("updated_at", sa.DateTime),
)


def _create_new_tables() -> None:
    op.create_table(
        staffos_db_name("resource_grants"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("resource_type", sa.String(length=16), nullable=False),
        sa.Column("resource_id", models.types.StringUUID(), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        sa.Column("subject_id", sa.String(length=32), nullable=False),
        sa.Column("subject_name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("include_descendants", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", models.types.StringUUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("resource_grant_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_type",
            "resource_id",
            "subject_type",
            "subject_id",
            name=staffos_db_name("resource_grant_unique"),
        ),
    )
    with op.batch_alter_table(staffos_db_name("resource_grants"), schema=None) as batch_op:
        # "Which resources of this type does this person reach": by subject.
        batch_op.create_index(
            staffos_db_name("resource_grant_subject_idx"),
            ["tenant_id", "resource_type", "subject_type", "subject_id"],
            unique=False,
        )
        # "Who may reach this resource": the access page and every per-resource check.
        batch_op.create_index(
            staffos_db_name("resource_grant_resource_idx"), ["tenant_id", "resource_type", "resource_id"], unique=False
        )

    op.create_table(
        staffos_db_name("resource_grant_audits"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("resource_type", sa.String(length=16), nullable=False),
        sa.Column("resource_id", models.types.StringUUID(), nullable=False),
        sa.Column("actor_account_id", models.types.StringUUID(), nullable=False),
        sa.Column("actor_external_id", sa.String(length=32), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("detail", models.types.LongText(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("resource_grant_audit_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("resource_grant_audits"), schema=None) as batch_op:
        batch_op.create_index(
            staffos_db_name("resource_grant_audit_resource_idx"),
            ["tenant_id", "resource_type", "resource_id", "created_at"],
            unique=False,
        )


def _create_old_tables() -> None:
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
        batch_op.create_index(
            staffos_db_name("agent_grant_subject_idx"), ["tenant_id", "subject_type", "subject_id"], unique=False
        )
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


def _drop_new_tables() -> None:
    with op.batch_alter_table(staffos_db_name("resource_grant_audits"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("resource_grant_audit_resource_idx"))
    op.drop_table(staffos_db_name("resource_grant_audits"))
    with op.batch_alter_table(staffos_db_name("resource_grants"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("resource_grant_resource_idx"))
        batch_op.drop_index(staffos_db_name("resource_grant_subject_idx"))
    op.drop_table(staffos_db_name("resource_grants"))


def _drop_old_tables() -> None:
    with op.batch_alter_table(staffos_db_name("authz_audits"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("authz_audit_agent_idx"))
    op.drop_table(staffos_db_name("authz_audits"))
    with op.batch_alter_table(staffos_db_name("agent_grants"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("agent_grant_agent_idx"))
        batch_op.drop_index(staffos_db_name("agent_grant_subject_idx"))
    op.drop_table(staffos_db_name("agent_grants"))


def upgrade():
    _create_new_tables()
    bind = op.get_bind()

    subjects: dict[tuple[str, str, str, str], dict[str, object]] = {}
    for row in bind.execute(sa.select(_old_grants)).mappings():
        key = (str(row["tenant_id"]), str(row["agent_id"]), row["subject_type"], row["subject_id"])
        merged = subjects.setdefault(
            key,
            {
                "id": str(uuid4()),
                "tenant_id": key[0],
                "resource_type": "agent",
                "resource_id": key[1],
                "subject_type": key[2],
                "subject_id": key[3],
                "subject_name": row["subject_name"],
                "include_descendants": row["include_descendants"],
                "level": "view",
                "expires_at": row["expires_at"],
                "created_by": str(row["created_by"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            },
        )
        if row["permission_key"] not in _AGENT_VIEW_KEYS:
            merged["level"] = "edit"
    if subjects:
        bind.execute(sa.insert(_new_grants), list(subjects.values()))

    audits = [
        {
            **{name: row[name] for name in _AUDIT_COLUMNS},
            "resource_type": "agent",
            "resource_id": row["agent_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in bind.execute(sa.select(_old_audits)).mappings()
    ]
    if audits:
        bind.execute(sa.insert(_new_audits), audits)

    _drop_old_tables()


def downgrade():
    _create_old_tables()
    bind = op.get_bind()

    rows = []
    for row in bind.execute(sa.select(_new_grants).where(_new_grants.c.resource_type == "agent")).mappings():
        keys = _AGENT_EDIT_KEYS if row["level"] == "edit" else _AGENT_VIEW_KEYS
        rows.extend(
            {
                "id": str(uuid4()),
                "tenant_id": row["tenant_id"],
                "agent_id": row["resource_id"],
                "subject_type": row["subject_type"],
                "subject_id": row["subject_id"],
                "subject_name": row["subject_name"],
                "include_descendants": row["include_descendants"],
                "permission_key": key,
                "expires_at": row["expires_at"],
                "created_by": row["created_by"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for key in keys
        )
    if rows:
        bind.execute(sa.insert(_old_grants), rows)

    audits = [
        {
            **{name: row[name] for name in _AUDIT_COLUMNS},
            "agent_id": row["resource_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in bind.execute(sa.select(_new_audits).where(_new_audits.c.resource_type == "agent")).mappings()
    ]
    if audits:
        bind.execute(sa.insert(_old_audits), audits)

    _drop_new_tables()
