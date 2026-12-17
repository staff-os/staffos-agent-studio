"""Where each workspace skill installed from the skill market came from.

One row per installed skill. It says which SkillHub coordinate (``@namespace/slug``) and which
version the skill was installed or last updated from, with that version's fingerprint -- what
SkillHub's ``check-updates`` compares against -- and which local version the install published.
That last one is how "changed here since" is told apart from "as installed": the skill's latest
published version is no longer the one this row recorded.

A coordinate is installed at most once per workspace, which the unique key holds. The row is not
removed when its skill is: the skills table is upstream's and deleting one fires nothing here.
Every read joins the skill and treats a row without one as absent, and installing the coordinate
again clears it (``service.install``).

Like every enterprise table it exists whether or not the feature is on (see ``ext_staffos``).
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import StringUUID
from staffos.db_names import staffos_db_name


class SkillMarketInstall(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("skill_market_installs")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("skill_market_install_pkey")),
        sa.UniqueConstraint("tenant_id", "skill_id", name=staffos_db_name("skill_market_install_skill_unique")),
        sa.UniqueConstraint(
            "tenant_id",
            "registry_namespace",
            "registry_slug",
            name=staffos_db_name("skill_market_install_coordinate_unique"),
        ),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    skill_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    registry_namespace: Mapped[str] = mapped_column(String(64), nullable=False)
    registry_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    installed_version: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SkillHub's version fingerprint, ``sha256:<hex>`` over the package's sorted ``path:sha256`` lines.
    fingerprint: Mapped[str] = mapped_column(String(80), nullable=False)
    #: The ``skill_versions.id`` the install or the last update published here.
    local_version_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    installed_by: Mapped[str] = mapped_column(StringUUID, nullable=False)
    installed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
