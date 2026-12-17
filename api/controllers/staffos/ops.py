"""Console endpoints for the operations overview, under ``/console/api/staffos/ops``.

Workspace admins and owners only, reads included -- the page is an inventory of every app and
agent in the workspace with their failure rates, which is past what data scoping lets a member
see, and the health panel describes the deployment itself.

Thin like the other enterprise controllers: parse the two query parameters the reads share (or the
small JSON body of the four writes), call ``staffos.ops``, return. The writes -- acting on an
alert, saving the settings, stopping a run -- land in the audit log like every other console
change. An unparseable ``range`` falls back to 24 hours rather
than 400s, for the same reason the home endpoints clamp ``limit``: this is a dashboard, and a bad
query string should not blank it.
"""

from __future__ import annotations

from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import ValidationError
from sqlalchemy.orm import Session
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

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
from staffos.ops import OpsRange, OpsService
from staffos.ops.alert_store import SILENCE_CHOICES_MINUTES
from staffos.ops.service import forget_cached
from staffos.ops.settings import Notification, Thresholds
from staffos.ops.stop import stop_run


def _require_admin(account: Account) -> None:
    if not account.is_admin_or_owner:
        raise Forbidden("the operations overview requires workspace admin or owner")


def _range() -> OpsRange:
    try:
        return OpsRange(request.args.get("range") or OpsRange.DAY.value)
    except ValueError:
        return OpsRange.DAY


def _include_debugger() -> bool:
    return request.args.get("include_debugger", "").lower() in ("1", "true", "yes")


@console_ns.route("/ops/summary")
class StaffOSOpsSummary(Resource):
    @console_ns.doc("staffos_ops_summary")
    @console_ns.doc(description="Workspace totals over a range, with the previous range for comparison.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.summary(
            session, tenant_id=current_tenant_id, range_=_range(), include_debugger=_include_debugger()
        ), 200


@console_ns.route("/ops/trends")
class StaffOSOpsTrends(Resource):
    @console_ns.doc("staffos_ops_trends")
    @console_ns.doc(description="Workspace totals per hour (24h) or per local day (7d, 30d).")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.trends(
            session,
            tenant_id=current_tenant_id,
            range_=_range(),
            include_debugger=_include_debugger(),
            timezone=current_user.timezone,
        ), 200


@console_ns.route("/ops/subjects")
class StaffOSOpsSubjects(Resource):
    @console_ns.doc("staffos_ops_subjects")
    @console_ns.doc(description="Every app and agent in the workspace with its numbers over the range.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.subjects(
            session,
            tenant_id=current_tenant_id,
            range_=_range(),
            include_debugger=_include_debugger(),
            timezone=current_user.timezone,
        ), 200


@console_ns.route("/ops/live")
class StaffOSOpsLive(Resource):
    @console_ns.doc("staffos_ops_live")
    @console_ns.doc(description="Runs in progress, forms waiting on people, queued turns and queue lengths.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.live(session, tenant_id=current_tenant_id), 200


@console_ns.route("/ops/health")
class StaffOSOpsHealth(Resource):
    @console_ns.doc("staffos_ops_health")
    @console_ns.doc(description="Whether each component a run depends on answers, and how fast.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        _require_admin(current_user)
        return OpsService.health(), 200


@console_ns.route("/ops/alerts")
class StaffOSOpsAlerts(Resource):
    @console_ns.doc("staffos_ops_alerts")
    @console_ns.doc(description="Conditions that need attention right now, most severe first.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.alerts(session, tenant_id=current_tenant_id), 200


@console_ns.route("/ops/alerts/history")
class StaffOSOpsAlertHistory(Resource):
    @console_ns.doc("staffos_ops_alert_history")
    @console_ns.doc(description="Alert occurrences still open or cleared in the last seven days, newest first.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.alert_history(session, tenant_id=current_tenant_id), 200


@console_ns.route("/ops/alerts/actions")
class StaffOSOpsAlertAction(Resource):
    @console_ns.doc("staffos_ops_alert_action")
    @console_ns.doc(
        description="Acknowledge, silence (minutes: 60, 240, 1440 or 10080) or unsilence an alert by fingerprint."
    )
    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    @with_current_user
    def post(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        body = request.get_json(silent=True) or {}
        fingerprint, action = body.get("fingerprint"), body.get("action")
        if not isinstance(fingerprint, str) or action not in ("acknowledge", "silence", "unsilence"):
            raise BadRequest("fingerprint and action (acknowledge, silence, unsilence) are required")
        minutes = body.get("minutes")
        if action == "silence" and minutes not in SILENCE_CHOICES_MINUTES:
            raise BadRequest(f"minutes must be one of {list(SILENCE_CHOICES_MINUTES)}")
        found = OpsService.act_on_alert(
            session,
            tenant_id=current_tenant_id,
            account_id=current_user.id,
            fingerprint=fingerprint,
            action=action,
            minutes=minutes,
        )
        if not found:
            # Cleared between the page's last poll and the click: nothing to act on.
            return {"result": "cleared"}, 409
        return {"result": "success"}, 200


@console_ns.route("/ops/settings")
class StaffOSOpsSettings(Resource):
    @console_ns.doc("staffos_ops_settings")
    @console_ns.doc(description="Alert thresholds and notification choices, with the defaults and who can be mailed.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.settings(session, tenant_id=current_tenant_id), 200

    @console_ns.doc("staffos_ops_settings_update")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    @with_current_user
    def put(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        body = request.get_json(silent=True) or {}
        try:
            thresholds = Thresholds.model_validate(body.get("thresholds") or {})
            notification = Notification.model_validate(body.get("notification") or {})
        except ValidationError as exc:
            raise BadRequest(
                exc.errors(include_url=False, include_context=False, include_input=False)[0]["msg"]
            ) from exc
        return OpsService.update_settings(
            session,
            tenant_id=current_tenant_id,
            account_id=current_user.id,
            thresholds=thresholds,
            notification=notification,
        ), 200


@console_ns.route("/ops/models")
class StaffOSOpsModels(Resource):
    @console_ns.doc("staffos_ops_models")
    @console_ns.doc(description="Calls, failures, tokens and latency per model over the range.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, session: Session):
        _require_admin(current_user)
        return OpsService.models(
            session, tenant_id=current_tenant_id, range_=_range(), include_debugger=_include_debugger()
        ), 200


@console_ns.route("/ops/runs/<uuid:run_id>/stop")
class StaffOSOpsStopRun(Resource):
    @console_ns.doc("staffos_ops_stop_run")
    @console_ns.doc(
        description="Stop a running workflow run of the workspace. With force, also end its record when no "
        "engine is left to receive the signal."
    )
    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    @with_current_user
    def post(self, current_user: Account, current_tenant_id: str, session: Session, run_id: UUID):
        _require_admin(current_user)
        body = request.get_json(silent=True) or {}
        result = stop_run(
            session,
            tenant_id=current_tenant_id,
            run_id=str(run_id),
            force=bool(body.get("force")),
            now=naive_utc_now(),
        )
        if result is None:
            raise NotFound("workflow run not found")
        forget_cached(current_tenant_id)
        return result, 200
