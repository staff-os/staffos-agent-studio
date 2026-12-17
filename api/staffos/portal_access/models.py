"""The two tables behind resource authorization (data permissions).

**One row per (resource, subject).** A row says that a portal-access person or organization may see
(``view``) or change (``edit``) one App, Agent, Skill or knowledge base (dataset). The questions
asked of this table are "which of them may this person see" and "may this person edit this one",
and both are a plain EXISTS over indexed columns on every database Dify supports -- no JSON
containment, no child table to join.

**Two levels, not permission keys.** What a level lets a person do is decided in ``policy`` for
each resource type, in terms of upstream's own permission keys (``agent.acl.edit`` and so on).
The console already gates every screen and route on those keys, so a level means exactly what
the same keys mean everywhere else in the product. Deleting a resource and managing who may reach
it are never granted: they stay with its owners and the workspace administrators.

**Subjects are portal-access ids, not accounts.** A grant can name someone who has never signed in
here, or an organization, and it takes effect the moment a matching person arrives.

Like every enterprise table, these exist whether or not the feature is on (see ``ext_staffos``):
a schema that follows a feature switch makes ``alembic autogenerate`` want to drop it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import LongText, StringUUID
from staffos.db_names import staffos_db_name


class SubjectType:
    USER = "user"
    ORG = "org"


class ResourceType(StrEnum):
    APP = "app"
    AGENT = "agent"
    SKILL = "skill"
    DATASET = "dataset"


class GrantLevel(StrEnum):
    VIEW = "view"
    EDIT = "edit"


class ResourceGrant(DefaultFieldsMixin, Base):
    STAFFOS_PROVIDER = "staffos"

    __tablename__ = staffos_db_name("resource_grants")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("resource_grant_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_type",
            "resource_id",
            "subject_provider",
            "subject_type",
            "subject_id",
            name=staffos_db_name("resource_grant_unique"),
        ),
        Index(
            staffos_db_name("resource_grant_subject_idx"), "tenant_id", "resource_type", "subject_type", "subject_id"
        ),
        Index(staffos_db_name("resource_grant_resource_idx"), "tenant_id", "resource_type", "resource_id"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    resource_type: Mapped[str] = mapped_column(String(16), nullable=False)
    resource_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    subject_provider: Mapped[str] = mapped_column(String(16), nullable=False, server_default=STAFFOS_PROVIDER)
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # Display name as the directory reported it when the grant was made. Shown, never matched.
    subject_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    include_descendants: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(StringUUID, nullable=False)


# Who may open an App's published web app (``staffos.portal_access.webapp``). The list of people and
# organizations is kept in the grants table under a resource type of its own, so matching a person
# -- directly, or through an organization and everything below it -- is the very clause the console
# grants use. Deliberately not a ``ResourceType``: nothing that walks the console's resource types
# (the access page, the per-person listing, the batch editor) should ever meet these rows.
WEBAPP_RESOURCE_TYPE = "webapp"
WEBAPP_USE_LEVEL = "use"


class WebAppAccessMode(StrEnum):
    # Anyone with the link, signed in or not -- upstream's only behaviour.
    PUBLIC = "public"
    # Anyone the portal vouches for.
    ORGANIZATION = "organization"
    # The people and organizations listed, plus the App's owners, the people granted the App or
    # agent in the console, and the workspace administrators.
    SPECIFIC = "specific"


# An App nobody has set: signed-in portal users only. Closing anonymous access is the point of
# the feature, and narrowing further is the owner's call.
DEFAULT_WEBAPP_ACCESS_MODE = WebAppAccessMode.ORGANIZATION


class WebAppAccessSetting(DefaultFieldsMixin, Base):
    """The access mode an App's owners chose for its web app. No row means the default."""

    __tablename__ = staffos_db_name("webapp_access_settings")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("webapp_access_setting_pkey")),
        sa.UniqueConstraint("tenant_id", "app_id", name=staffos_db_name("webapp_access_setting_unique")),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    access_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    updated_by: Mapped[str] = mapped_column(StringUUID, nullable=False)


class ResourceGrantAudit(DefaultFieldsMixin, Base):
    """Append-only record of every grant change: who, which resource, before and after."""

    __tablename__ = staffos_db_name("resource_grant_audits")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("resource_grant_audit_pkey")),
        Index(
            staffos_db_name("resource_grant_audit_resource_idx"),
            "tenant_id",
            "resource_type",
            "resource_id",
            "created_at",
        ),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    resource_type: Mapped[str] = mapped_column(String(16), nullable=False)
    resource_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    actor_account_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    actor_external_id: Mapped[str] = mapped_column(String(32), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    # JSON text rather than a JSON column: written once, read by people, never queried into.
    detail: Mapped[str] = mapped_column(LongText, nullable=False, default="{}")
