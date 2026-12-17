"""staffos skill market: where each installed workspace skill came from

Revision ID: b7d41e9c2a58
Revises: f1e8a0c3d926
Create Date: 2026-10-31 15:00:00.000000

Backs the skill market (docs/staffos/skill-market-integration.md): installing workspace skills
from a SkillHub registry and updating them later. One row per installed skill, recording its
SkillHub coordinate, the version and fingerprint it came from, and the local version that install
published -- which is how a skill changed here since is told apart from one left as installed.

Created on every deployment regardless of whether the market is enabled, for the reason the
earlier staffos revisions record: a switch decides whether endpoints answer, not what the schema is.
"""

import sqlalchemy as sa
from alembic import op

import models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "b7d41e9c2a58"
down_revision = "f1e8a0c3d926"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("skill_market_installs"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("skill_id", models.types.StringUUID(), nullable=False),
        sa.Column("registry_namespace", sa.String(length=64), nullable=False),
        sa.Column("registry_slug", sa.String(length=64), nullable=False),
        sa.Column("installed_version", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=80), nullable=False),
        sa.Column("local_version_id", models.types.StringUUID(), nullable=False),
        sa.Column("installed_by", models.types.StringUUID(), nullable=False),
        sa.Column("installed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("skill_market_install_pkey")),
        sa.UniqueConstraint("tenant_id", "skill_id", name=staffos_db_name("skill_market_install_skill_unique")),
        sa.UniqueConstraint(
            "tenant_id",
            "registry_namespace",
            "registry_slug",
            name=staffos_db_name("skill_market_install_coordinate_unique"),
        ),
    )


def downgrade():
    op.drop_table(staffos_db_name("skill_market_installs"))
