"""staffos managed agents: workspace tokens for the public API

Revision ID: c7f1a93e5d82
Revises: b4c2d80f1a37
Create Date: 2026-09-16 14:00:00.000000

Backs P3 of docs/staffos/managed-agents-comparison.md: the tenant-level credential the public
Managed Agents API authenticates with, parallel to Anthropic's PAT/SAT.

A table of its own rather than rows in upstream's `api_tokens`. That table is keyed on an app or
a dataset and its rows are read by upstream's auth chain; a tenant-wide grant filed there would
either need that chain taught about a third resource type or would ride in under a scoping rule
written for app keys. Keeping the enterprise grant enterprise-side means changing it cannot
change what an upstream key can reach.

Only the digest is stored -- the plaintext is returned once, at creation, and is unrecoverable
afterwards. `token_hash` is unique because two rows sharing one digest would make "which grant is
this" ambiguous at the moment it matters, and indexed because authentication resolves a token to
its row on every public request, which makes this lookup the hot path of the whole surface.

`expires_at` and `revoked_at` stay separate columns: one says nobody renewed it, the other says
somebody decided it had to stop, and an incident review needs the difference.

Created on every deployment regardless of STAFFOS_MANAGED_PUBLIC_API_ENABLED, for the reason the
previous two revisions record: the switch decides whether the endpoints answer, not whether the
schema exists.
"""

import sqlalchemy as sa
from alembic import op

import models as models
from staffos.db_names import staffos_db_name

# revision identifiers, used by Alembic.
revision = "c7f1a93e5d82"
down_revision = "b4c2d80f1a37"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        staffos_db_name("managed_tokens"),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("token_prefix", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by", models.types.StringUUID(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_token_pkey")),
    )
    with op.batch_alter_table(staffos_db_name("managed_tokens"), schema=None) as batch_op:
        # The hot path: one indexed equality per authenticated request.
        batch_op.create_index(staffos_db_name("managed_token_hash_idx"), ["token_hash"], unique=True)
        batch_op.create_index(staffos_db_name("managed_token_tenant_idx"), ["tenant_id", "created_at"], unique=False)


def downgrade():
    with op.batch_alter_table(staffos_db_name("managed_tokens"), schema=None) as batch_op:
        batch_op.drop_index(staffos_db_name("managed_token_tenant_idx"))
        batch_op.drop_index(staffos_db_name("managed_token_hash_idx"))

    op.drop_table(staffos_db_name("managed_tokens"))
