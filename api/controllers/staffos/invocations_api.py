"""Console endpoints for the invocation log, under ``/console/api/staffos/invocations``.

Read-only: a filtered list of every run of every app in the workspace, and the same filters as a
CSV download. Workspace owners and administrators only -- the list names who ran what, across apps
its reader may not otherwise see.

On the enterprise console blueprint, so it follows STAFFOS_EXTENSION_ENABLED for its existence;
while STAFFOS_INVOCATION_LOG_ENABLED is off it answers ``invocation_log_disabled`` (404), which the
page reads as "not switched on here" rather than as an error.

Thin on purpose (``scripts/lint_controller_sqlalchemy.py`` keeps queries out of controllers): the
rules live in ``staffos.invocations.query``.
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
from staffos.invocations import query

_DISABLED = ({"code": "invocation_log_disabled", "message": "The invocation log is not switched on."}, 404)


def _require_admin(account: Account) -> None:
    if not account.is_admin_or_owner:
        raise Forbidden("the invocation log is for workspace owners and administrators")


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


@console_ns.route("/invocations")
class StaffOSInvocations(Resource):
    @console_ns.doc("staffos_invocations")
    @console_ns.doc(description="Every run of every app in the workspace, newest first, filtered.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        if not dify_config.STAFFOS_INVOCATION_LOG_ENABLED:
            return _DISABLED
        filters = _filters()
        if not isinstance(filters, query.Filters):
            return filters
        page = _int_arg("page", 1, low=1, high=100_000)
        limit = _int_arg("limit", 20, low=1, high=query.MAX_PAGE_SIZE)
        rows, total = query.page(session, current_tenant_id, filters, page=page, limit=limit)
        return {
            "data": rows,
            "total": total,
            "page": page,
            "limit": limit,
            "default_days": query.DEFAULT_DAYS,
        }, 200


@console_ns.route("/invocations/export")
class StaffOSInvocationExport(Resource):
    @console_ns.doc("staffos_invocations_export")
    @console_ns.doc(description="The same filters as a CSV download, at most 50,000 rows.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        if not dify_config.STAFFOS_INVOCATION_LOG_ENABLED:
            return _DISABLED
        filters = _filters()
        if not isinstance(filters, query.Filters):
            return filters
        filename = f"invocations-{naive_utc_now():%Y%m%d-%H%M%S}.csv"
        return Response(
            stream_with_context(query.export_csv(current_tenant_id, filters)),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
