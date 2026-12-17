"""staffos portal-access: who may open an App's published web app

Revision ID: 8a4f1c7d2e93
Revises: 3f8d2b6c9a17
Create Date: 2026-10-24 10:00:00.000000

Upstream serves every published web app to anyone holding its link. With portal-access on, an App's
owners now choose between "anyone with the link", "anyone signed in to the portal" and "these
people and organizations" (staffos.portal_access.webapp). This table holds that choice; an App with
no row gets the default, "anyone signed in to the portal". The list of people and organizations
needs no table of its own: it is kept in ``staffos_resource_grants`` under resource type
``webapp``.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "8a4f1c7d2e93"
down_revision = "3f8d2b6c9a17"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("webapp_access_settings"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("access_mode", sa.String(length=16), nullable=False),
        sa.Column("updated_by", models.types.StringUUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("webapp_access_setting_pkey")),
        sa.UniqueConstraint("tenant_id", "app_id", name=staffos_db_name("webapp_access_setting_unique")),
    )


def downgrade():
    resource_grants = sa.table(staffos_db_name("resource_grants"), sa.column("resource_type"))
    op.execute(resource_grants.delete().where(resource_grants.c.resource_type == op.inline_literal("webapp")))
    resource_grant_audits = sa.table(staffos_db_name("resource_grant_audits"), sa.column("resource_type"))
    op.execute(
        resource_grant_audits.delete().where(resource_grant_audits.c.resource_type == op.inline_literal("webapp"))
    )
    op.drop_table(staffos_db_name("webapp_access_settings"))
