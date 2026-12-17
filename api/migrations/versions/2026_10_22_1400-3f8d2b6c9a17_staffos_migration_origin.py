"""staffos resource migration: record each resource's origin next to its lineage

Revision ID: 3f8d2b6c9a17
Revises: 7c2e9a4b1d63
Create Date: 2026-10-22 14:00:00.000000

The lineage map knew which resource here a resource from the *exporting* workspace became. That
identifies the same object only one hop away: skills, agents and custom tools get fresh ids when
imported, so after A -> B, a package exported from B no longer carries A's ids, and a later import
of A's package into C (or B's back into A) took the same object for a stranger with the same name.

Each row now also records the resource's origin -- the workspace it was first created in and its
id there -- which packages carry from hop to hop. Matching on it makes "this is the same object,
update it" hold however the package travelled. Nullable: rows written before this revision have
their source as their origin, which is what the matcher assumes when it is null.
"""

import sqlalchemy as sa
from alembic import op

from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "3f8d2b6c9a17"
down_revision = "7c2e9a4b1d63"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table(staffos_db_name("migration_resource_maps"), schema=None) as batch_op:
        batch_op.add_column(sa.Column("origin_tenant_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("origin_id", sa.String(length=64), nullable=True))
        batch_op.create_index(
            staffos_db_name("migration_resource_map_origin_idx"),
            ["tenant_id", "resource_type", "origin_tenant_id", "origin_id"],
            unique=False,
        )
        batch_op.create_index(
            staffos_db_name("migration_resource_map_target_idx"),
            ["tenant_id", "resource_type", "target_id"],
            unique=False,
        )


def downgrade():
    with op.batch_alter_table(staffos_db_name("migration_resource_maps"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("migration_resource_map_target_idx"))
        batch_op.drop_index(staffos_db_name("migration_resource_map_origin_idx"))
        batch_op.drop_column("origin_id")
        batch_op.drop_column("origin_tenant_id")
