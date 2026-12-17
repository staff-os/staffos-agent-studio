"""Reading the audit log back: the console's filtered pages, and the CSV export.

A workspace's administrators see its rows, and the rows that belong to no workspace -- a sign-in
that failed before anybody was known. On this deployment everyone joins the one workspace, so in
practice that is all of them.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.db.session_factory import get_session_maker

from .models import AuditLog

MAX_PAGE_SIZE = 100
MAX_EXPORT_ROWS = 50_000
OUTCOMES = ("success", "failure")

CSV_COLUMNS = (
    "time_utc",
    "event",
    "actor_name",
    "actor_email",
    "actor_account_id",
    "portal_user_id",
    "portal_user_name",
    "method",
    "route",
    "path",
    "resource_type",
    "resource_id",
    "status_code",
    "ip_address",
    "user_agent",
    "detail",
)


@dataclass(frozen=True)
class Filters:
    # Matches the actor (console name or email, portal id or name) or the path.
    keyword: str = ""
    event: str = ""
    outcome: str = ""
    since: datetime | None = None
    until: datetime | None = None


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def parse_filters(args: Mapping[str, str]) -> Filters:
    """The query string as filters. Raises ``ValueError`` for a malformed one."""
    outcome = args.get("outcome") or ""
    if outcome and outcome not in OUTCOMES:
        raise ValueError("outcome must be success or failure")
    return Filters(
        keyword=(args.get("keyword") or "").strip()[:128],
        event=(args.get("event") or "").strip()[:32],
        outcome=outcome,
        since=_instant(args.get("since")),
        until=_instant(args.get("until")),
    )


def _statement(tenant_id: str, filters: Filters):
    stmt = sa.select(AuditLog).where(sa.or_(AuditLog.tenant_id == tenant_id, AuditLog.tenant_id.is_(None)))
    if filters.keyword:
        pattern = f"%{filters.keyword}%"
        stmt = stmt.where(
            sa.or_(
                AuditLog.actor_name.ilike(pattern),
                AuditLog.actor_email.ilike(pattern),
                AuditLog.actor_external_id == filters.keyword,
                AuditLog.actor_external_name.ilike(pattern),
                AuditLog.path.ilike(pattern),
            )
        )
    if filters.event:
        stmt = stmt.where(AuditLog.event == filters.event)
    if filters.outcome == "success":
        stmt = stmt.where(AuditLog.status_code < 400)
    elif filters.outcome == "failure":
        stmt = stmt.where(AuditLog.status_code >= 400)
    if filters.since is not None:
        stmt = stmt.where(AuditLog.created_at >= filters.since)
    if filters.until is not None:
        stmt = stmt.where(AuditLog.created_at < filters.until)
    return stmt


def page(session: Session, tenant_id: str, filters: Filters, *, page: int, limit: int) -> tuple[list[AuditLog], int]:
    stmt = _statement(tenant_id, filters)
    total = session.scalar(sa.select(sa.func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).offset((page - 1) * limit).limit(limit)
    ).all()
    return list(rows), int(total)


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


def to_dict(row: AuditLog) -> dict[str, object]:
    return {
        "id": row.id,
        "created_at": _iso(row.created_at),
        "event": row.event,
        "actor": {
            "account_id": row.actor_account_id,
            "name": row.actor_name,
            "email": row.actor_email,
            "portal_user_id": row.actor_external_id,
            "portal_user_name": row.actor_external_name,
        },
        "method": row.method,
        "route": row.route,
        "path": row.path,
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "status_code": row.status_code,
        "ip_address": row.ip_address,
        "user_agent": row.user_agent,
        "detail": row.detail,
    }


def _csv_line(values: list[object]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(values)
    return buffer.getvalue()


def export_csv(tenant_id: str, filters: Filters) -> Iterator[str]:
    """The matching rows as CSV, newest first, at most ``MAX_EXPORT_ROWS``.

    A generator with a session of its own, so the response can stream it after the request's own
    session is gone. Starts with a byte order mark, which is what makes Excel read the Chinese in
    names as UTF-8.
    """
    yield "\ufeff" + _csv_line(list(CSV_COLUMNS))
    stmt = _statement(tenant_id, filters).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    with get_session_maker()() as session:
        for row in session.scalars(stmt.limit(MAX_EXPORT_ROWS).execution_options(yield_per=1000)):
            yield _csv_line(
                [
                    _iso(row.created_at),
                    row.event,
                    row.actor_name,
                    row.actor_email,
                    row.actor_account_id or "",
                    row.actor_external_id,
                    row.actor_external_name,
                    row.method,
                    row.route,
                    row.path,
                    row.resource_type,
                    row.resource_id,
                    row.status_code,
                    row.ip_address,
                    row.user_agent,
                    row.detail,
                ]
            )
