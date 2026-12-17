"""Which portal user a web app visitor was.

Upstream runs a web app as an ``EndUser``: an anonymous record per browser and App, made when the
visitor is handed a passport. It knows a session id and nothing about the person. With the web
app gate on (``staffos.portal_access.webapp``) every request is checked against the portal session
anyway, so the gate writes down whom it let in under which passport, and the invocation log reads
that back as the run's operator instead of a session id.

One row per end user, holding the last person seen behind it. A browser shared between two people
is the case this gets wrong: runs before the switch read as the second person's. The row says
when it was last confirmed (``updated_at``), which is as far as the record goes.

Like every other enterprise table, it exists whether or not the switch is on; see
``staffos/managed/models.py`` for why schema never follows a feature flag.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import StringUUID
from staffos.db_names import staffos_db_name


class EndUserIdentity(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("end_user_identities")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("end_user_identity_pkey")),
        sa.UniqueConstraint("end_user_id", name=staffos_db_name("end_user_identity_end_user_unique")),
        sa.Index(staffos_db_name("end_user_identity_external_idx"), "tenant_id", "external_user_id"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    end_user_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
