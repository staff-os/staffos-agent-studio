"""Overview-page endpoints.

Thin by design: parse one query parameter, call the aggregation in ``staffos.home``, dump. The
queries are not here because ``scripts/lint_controller_sqlalchemy.py`` forbids new SQLAlchemy in
controllers, and because a request handler is a poor place to test a five-way join from.

Both endpoints are read-only and scoped to the caller's workspace. No ``enterprise_license_required``
decorator: these paths sit under ``/console/api/``, which ``app_factory._LICENSE_GATED_SURFACES``
already gates for an ENTERPRISE deployment with an invalid licence. Adding the decorator would
duplicate that check and take a second dependency on an upstream symbol for no behaviour change.
"""

from flask import request
from flask_restx import Resource
from sqlalchemy.orm import Session

from controllers.common.session import with_session
from controllers.console.wraps import (
    account_initialization_required,
    setup_required,
    with_current_tenant_id,
    with_current_user_id,
)
from controllers.staffos.console_api import console_ns
from libs.login import login_required
from staffos.home import HomeService
from staffos.home.service import items_to_dicts

# The overview renders six todo rows and five activity rows above the fold. The ceiling is what
# stops a caller from turning either list into an export endpoint.
_DEFAULT_LIMIT = 10
_MAX_LIMIT = 50


def _limit() -> int:
    """Read ``?limit=``, clamped. An unparseable value falls back rather than 400s: the overview
    is a dashboard, and a bad query string should not blank a section."""
    raw = request.args.get("limit")
    if raw is None:
        return _DEFAULT_LIMIT

    try:
        value = int(raw)
    except ValueError:
        return _DEFAULT_LIMIT

    return max(1, min(value, _MAX_LIMIT))


@console_ns.route("/home/todos")
class StaffOSHomeTodos(Resource):
    @console_ns.doc("staffos_home_todos")
    @console_ns.doc(description="Work waiting on the current account, aggregated across apps.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_user_id
    @with_current_tenant_id
    def get(self, current_tenant_id: str, current_user_id: str, session: Session):
        items = HomeService.todos(
            session=session,
            tenant_id=current_tenant_id,
            account_id=current_user_id,
            limit=_limit(),
        )
        return {"items": items_to_dicts(items)}, 200


@console_ns.route("/home/activity")
class StaffOSHomeActivity(Resource):
    @console_ns.doc("staffos_home_activity")
    @console_ns.doc(description="Recent changes in the current workspace.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session):
        items = HomeService.activity(
            session=session,
            tenant_id=current_tenant_id,
            limit=_limit(),
        )
        return {"items": items_to_dicts(items)}, 200
