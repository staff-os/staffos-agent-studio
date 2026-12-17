"""The audit log table.

One row per thing that happened: a change made in the console, a sign-in or sign-out, a web app
visit turned away. Written once and never updated; the only delete is the retention purge
(``tasks``). There is no endpoint that edits or removes a row, so an administrator cannot tidy
away what an administrator did.

**Who, as both systems know them.** The console account (id, name and email, copied at the time
-- an account renamed or deleted later does not rewrite history) and, with portal-access on, the
portal identity behind it. Either can be missing: a failed password sign-in has neither, a local
administrator has no portal identity.

**What, without the payload.** The method, the route as declared (``/apps/<uuid:app_id>/...``,
which groups) and the path as called (which names the resource), the first id in the path as the
resource, and the response status. Request bodies are never kept: they carry passwords, API keys
and whatever people paste into prompts, and an audit table full of those is a second thing to
protect rather than a protection.

Like every other enterprise table, it exists whether or not the switch is on; see
``staffos/managed/models.py`` for why schema never follows a feature flag.
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from libs.datetime_utils import naive_utc_now
from libs.uuid_utils import uuidv7
from models.base import Base
from models.types import LongText, StringUUID
from staffos.db_names import staffos_db_name


class AuditEvent:
    # A request that changed something in the console (or read something worth knowing about,
    # such as an export); the route and method say what.
    REQUEST = "console.request"
    SIGNIN = "auth.signin"
    SIGNIN_FAILED = "auth.signin_failed"
    SIGNOUT = "auth.signout"
    WEBAPP_DENIED = "webapp.denied"


class AuditLog(Base):
    __tablename__ = staffos_db_name("audit_logs")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("audit_log_pkey")),
        Index(staffos_db_name("audit_log_tenant_idx"), "tenant_id", "created_at"),
        Index(staffos_db_name("audit_log_actor_idx"), "actor_account_id", "created_at"),
        Index(staffos_db_name("audit_log_created_idx"), "created_at"),
    )

    # No ``updated_at``, unlike the other enterprise tables: a row is never updated.
    id: Mapped[str] = mapped_column(StringUUID, primary_key=True, default=lambda: str(uuidv7()))
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=naive_utc_now, server_default=sa.func.current_timestamp()
    )
    tenant_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    event: Mapped[str] = mapped_column(String(32), nullable=False)

    actor_account_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    actor_email: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    actor_external_id: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    actor_external_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    method: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    route: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    path: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status_code: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)

    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # JSON text: written once, read by people, never queried into.
    detail: Mapped[str] = mapped_column(LongText, nullable=False, default="{}")
