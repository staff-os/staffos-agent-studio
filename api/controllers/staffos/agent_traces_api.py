"""Console endpoints for local Agent traces, under ``/console/api/staffos``.

Two ways in, matching the two ways upstream's own "external trace" status is asked for
(``controllers/console/agent/tracing_runs.py``), and admitted the same way:

* ``/agent/<agent_id>/traces/<message_id>`` -- a message in an Agent's own log. Whoever may manage
  the Agent's logs (``AGENT_LOG_MANAGE``) may read its traces.
* ``/apps/<app_id>/traces/<source_kind>/<source_id>`` -- a message, a workflow run or a node
  execution of an app: an Agent node's line in an Agent log that came from a workflow, and every
  row of the invocation log. Whoever may read the app's logs (``APP_LOG_AND_ANNOTATION``) may --
  and, when the app is an Agent's, whoever may manage that Agent's logs. ``PlainApp`` alone does
  not check an Agent's app at all (its locator steps aside for an agent binding, and a check with
  nothing located is skipped), and unlike upstream's status this can carry content, so every app
  route here pairs it with ``AgentBehindApp`` the way ``controllers/console/app/app.py`` does.

A trace shows no more than those logs already do *until* content is kept, and content is kept
only while somebody has opened the app's content window -- so opening one asks for what changing
the app's tracing settings asks for upstream (an editor role, plus ``AGENT_EDIT`` /
``APP_TRACING_CONFIG``). Opening and closing are writes on this blueprint, so the audit log
records them with who did it.

While ``STAFFOS_AGENT_TRACE_ENABLED`` is off every path answers ``agent_trace_disabled`` (404),
which the console reads as "not on here" and renders nothing for.

Thin on purpose (``scripts/lint_controller_sqlalchemy.py``): the rules are in ``staffos.traces``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from werkzeug.exceptions import NotFound

from configs import dify_config
from controllers.common.rbac import AgentBehindApp, AgentId, PlainApp, RBACCheck
from controllers.console.flask_admission import console_account_admission
from controllers.console.wraps import RBACPermission
from controllers.staffos.console_api import console_ns
from extensions.ext_application_services import application_services
from machinery.context import RequestContext
from models.account import TenantAccountRole
from services.agent.agent_app_contracts import AgentAppNotFoundError
from services.tracing.errors import TraceCollectionNotFoundError
from staffos.traces import content_window, lookup

_DISABLED = ({"code": "agent_trace_disabled", "message": "Local agent traces are not switched on."}, 404)
_EDIT_ROLES = frozenset({TenantAccountRole.OWNER, TenantAccountRole.ADMIN, TenantAccountRole.EDITOR})

type SourceKind = Literal["message", "workflow", "node"]
_source_kind = TypeAdapter(SourceKind)

Reply = tuple[dict[str, Any], int]


class WindowPayload(BaseModel):
    hours: int = Field(ge=1, le=content_window.MAX_HOURS)


def _agent_app_id(context: RequestContext, agent_id: UUID) -> str:
    try:
        return application_services().agent_tracing_configs.resolve_app_id(context, str(agent_id))
    except AgentAppNotFoundError as error:
        raise NotFound("Agent not found") from error


def _guarded(call: Callable[[], Reply]) -> Reply:
    if not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return _DISABLED
    try:
        return call()
    except TraceCollectionNotFoundError as error:
        return {"code": error.code, "message": "The trace source does not exist in this application."}, 404


def _trace(context: RequestContext, app_id: str, source_kind: SourceKind, source_id: str) -> Reply:
    return lookup.trace_for(
        tenant_id=context.active_workspace_id, app_id=app_id, source_kind=source_kind, source_id=source_id
    ), 200


def _window(context: RequestContext, app_id: str) -> Reply:
    return lookup.window_for(tenant_id=context.active_workspace_id, app_id=app_id), 200


def _open_window(context: RequestContext, app_id: str) -> Reply:
    try:
        payload = WindowPayload.model_validate(request.get_json(silent=True) or {})
    except ValidationError as exc:
        return {"code": "invalid_request", "message": str(exc)}, 400
    content_window.open_window(context.active_workspace_id, app_id, account_id=context.account_id, hours=payload.hours)
    return _window(context, app_id)


def _close_window(context: RequestContext, app_id: str) -> Reply:
    content_window.close_window(context.active_workspace_id, app_id)
    return _window(context, app_id)


@console_ns.route("/agent/<uuid:agent_id>/traces/<uuid:message_id>")
class StaffOSAgentMessageTrace(Resource):
    @console_ns.doc("staffos_agent_message_trace")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_LOG_MANAGE, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID, message_id: UUID):
        return _guarded(lambda: _trace(context, _agent_app_id(context, agent_id), "message", str(message_id)))


@console_ns.route("/apps/<uuid:app_id>/traces/<string:source_kind>/<uuid:source_id>")
class StaffOSAppTrace(Resource):
    @console_ns.doc("staffos_app_trace", params={"source_kind": {"enum": ["message", "workflow", "node"]}})
    @console_account_admission(
        rbac_checks=[
            RBACCheck(RBACPermission.APP_LOG_AND_ANNOTATION, PlainApp()),
            RBACCheck(RBACPermission.AGENT_LOG_MANAGE, AgentBehindApp()),
        ]
    )
    def get(self, context: RequestContext, app_id: UUID, source_kind: str, source_id: UUID):
        try:
            kind = _source_kind.validate_python(source_kind)
        except ValidationError:
            return {"code": "invalid_source_kind", "message": "source_kind is message, workflow or node."}, 400
        return _guarded(lambda: _trace(context, str(app_id), kind, str(source_id)))


@console_ns.route("/agent/<uuid:agent_id>/trace-content-window")
class StaffOSAgentTraceContentWindow(Resource):
    @console_ns.doc("staffos_agent_trace_content_window")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID):
        return _guarded(lambda: _window(context, _agent_app_id(context, agent_id)))

    @console_account_admission(allowed_roles=_EDIT_ROLES, rbac_checks=[RBACCheck(RBACPermission.AGENT_EDIT, AgentId())])
    def put(self, context: RequestContext, agent_id: UUID):
        return _guarded(lambda: _open_window(context, _agent_app_id(context, agent_id)))

    @console_account_admission(allowed_roles=_EDIT_ROLES, rbac_checks=[RBACCheck(RBACPermission.AGENT_EDIT, AgentId())])
    def delete(self, context: RequestContext, agent_id: UUID):
        return _guarded(lambda: _close_window(context, _agent_app_id(context, agent_id)))


@console_ns.route("/apps/<uuid:app_id>/trace-content-window")
class StaffOSAppTraceContentWindow(Resource):
    @console_ns.doc("staffos_app_trace_content_window")
    @console_account_admission(
        rbac_checks=[
            RBACCheck(RBACPermission.APP_MONITOR, PlainApp()),
            RBACCheck(RBACPermission.AGENT_MONITOR, AgentBehindApp()),
        ]
    )
    def get(self, context: RequestContext, app_id: UUID):
        return _guarded(lambda: _window(context, str(app_id)))

    @console_account_admission(
        allowed_roles=_EDIT_ROLES,
        rbac_checks=[
            RBACCheck(RBACPermission.APP_TRACING_CONFIG, PlainApp()),
            RBACCheck(RBACPermission.AGENT_EDIT, AgentBehindApp()),
        ],
    )
    def put(self, context: RequestContext, app_id: UUID):
        return _guarded(lambda: _open_window(context, str(app_id)))

    @console_account_admission(
        allowed_roles=_EDIT_ROLES,
        rbac_checks=[
            RBACCheck(RBACPermission.APP_TRACING_CONFIG, PlainApp()),
            RBACCheck(RBACPermission.AGENT_EDIT, AgentBehindApp()),
        ],
    )
    def delete(self, context: RequestContext, app_id: UUID):
        return _guarded(lambda: _close_window(context, str(app_id)))
