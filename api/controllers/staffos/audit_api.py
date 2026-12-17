"""Console endpoints for the audit log, under ``/console/api/staffos/audit-logs``.

Read-only by design: a list with filters, and the same filters as a CSV download. Nothing here
edits or deletes a row -- the retention purge is the only delete there is (``staffos.audit``).
Workspace owners and administrators only.

On the enterprise console blueprint, so it follows STAFFOS_EXTENSION_ENABLED for its existence;
while STAFFOS_AUDIT_LOG_ENABLED is off it answers ``audit_log_disabled`` (404), which the page
reads as "not switched on here" rather than as an error.

Thin on purpose (``scripts/lint_controller_sqlalchemy.py`` keeps queries out of controllers): the
rules live in ``staffos.audit.query``.
"""

from __future__ import annotations

from typing import Any

from flask import Response, request, stream_with_context
from flask_restx import Resource
from sqlalchemy.orm import Session
from werkzeug.exceptions import Forbidden

from configs import dify_config
from controllers.common.session import with_session
from controllers.console.wraps import (
    account_initialization_required,
    setup_required,
    with_current_tenant_id,
    with_current_user,
)
from controllers.staffos.console_api import console_ns
from libs.datetime_utils import naive_utc_now
from libs.login import login_required
from models.account import Account
from staffos.audit import query

_DISABLED = ({"code": "audit_log_disabled", "message": "The audit log is not switched on."}, 404)


def _require_admin(account: Account) -> None:
    if not account.is_admin_or_owner:
        raise Forbidden("the audit log is for workspace owners and administrators")


def _filters() -> query.Filters | tuple[dict[str, Any], int]:
    try:
        return query.parse_filters(request.args)
    except ValueError as exc:
        return {"code": "invalid_filters", "message": str(exc)}, 400


def _int_arg(name: str, default: int, *, low: int, high: int) -> int:
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(value, high))


@console_ns.route("/audit-logs")
class StaffOSAuditLogs(Resource):
    @console_ns.doc("staffos_audit_logs")
    @console_ns.doc(description="The workspace's audit log, newest first, filtered.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        if not dify_config.STAFFOS_AUDIT_LOG_ENABLED:
            return _DISABLED
        filters = _filters()
        if not isinstance(filters, query.Filters):
            return filters
        page = _int_arg("page", 1, low=1, high=100_000)
        limit = _int_arg("limit", 20, low=1, high=query.MAX_PAGE_SIZE)
        rows, total = query.page(session, current_tenant_id, filters, page=page, limit=limit)
        return {
            "data": [query.to_dict(row) for row in rows],
            "total": total,
            "page": page,
            "limit": limit,
            "retention_days": dify_config.STAFFOS_AUDIT_LOG_RETENTION_DAYS,
        }, 200


@console_ns.route("/audit-logs/export")
class StaffOSAuditLogExport(Resource):
    @console_ns.doc("staffos_audit_logs_export")
    @console_ns.doc(description="The same filters as a CSV download, at most 50,000 rows.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        if not dify_config.STAFFOS_AUDIT_LOG_ENABLED:
            return _DISABLED
        filters = _filters()
        if not isinstance(filters, query.Filters):
            return filters
        filename = f"audit-log-{naive_utc_now():%Y%m%d-%H%M%S}.csv"
        return Response(
            stream_with_context(query.export_csv(current_tenant_id, filters)),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
