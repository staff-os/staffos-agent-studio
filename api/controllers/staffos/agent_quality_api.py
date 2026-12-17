"""Console endpoints for Agent quality, under ``/console/api/staffos``.

* ``/agent/<agent_id>/eval-cases`` -- the Agent's case set: list, add, edit, delete, and add one
  from a message in the Agent's logs.
* ``/agent/<agent_id>/eval-groups`` -- repeated evaluation runs: start one, list them, read one
  (pass@k / pass^k per case), compare two (regressions and improvements).
* ``/agent/<agent_id>/run-limits`` -- the Agent's own run limits, the deployment caps, and what a
  turn is actually held to.

Admitted the way upstream admits the matching actions on an Agent: reading results needs
``AGENT_MONITOR``, changing cases and starting runs ``AGENT_TEST_AND_RUN`` (upstream's Evaluation
asks the same of its own run endpoint), changing limits ``AGENT_EDIT`` with an editor role.
Writes are POST and DELETE only -- the blueprint's CORS allows no other method -- and every
write is on this blueprint, so the audit log records it.

Evaluation answers ``evaluation_unavailable`` (404) while upstream's Evaluation is not served here
-- see ``STAFFOS_EVALUATION_ENABLED`` -- which the console reads as "not on here".

Thin on purpose (``scripts/lint_controller_sqlalchemy.py``): the rules are in ``staffos.quality``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ValidationError
from werkzeug.exceptions import NotFound

from controllers.common.rbac import AgentId, RBACCheck
from controllers.console.flask_admission import console_account_admission
from controllers.console.wraps import RBACPermission
from controllers.staffos.console_api import console_ns
from extensions.ext_application_services import application_services
from machinery.context import RequestContext
from models.account import TenantAccountRole
from services.agent.agent_app_contracts import AgentAppNotFoundError
from services.errors.base import NoPermissionError
from services.errors.evaluation import (
    EvaluationDatasetInvalidError,
    EvaluationFrameworkNotConfiguredError,
    EvaluationMaxConcurrentRunsError,
    EvaluationNotFoundError,
)
from staffos.quality import evals, limits

_EDIT_ROLES = frozenset({TenantAccountRole.OWNER, TenantAccountRole.ADMIN, TenantAccountRole.EDITOR})

Reply = tuple[Any, int]


class _FromMessagePayload(BaseModel):
    keep_answer: bool = False


def _body[T: BaseModel](model: type[T]) -> T:
    return model.model_validate(request.get_json(silent=True) or {})


def _guarded(call: Callable[[], Reply]) -> Reply:
    """Map this layer's and upstream Evaluation's refusals to codes the console can show."""
    try:
        return call()
    except ValidationError as exc:
        return {"code": "invalid_request", "message": str(exc)}, 400
    except evals.QualityError as exc:
        return {"code": exc.code, "message": exc.message}, exc.status
    except EvaluationNotFoundError as exc:
        return {"code": "evaluation_not_configured", "message": exc.description}, 400
    except EvaluationFrameworkNotConfiguredError as exc:
        return {"code": "evaluation_framework_not_configured", "message": exc.description}, 400
    except EvaluationDatasetInvalidError as exc:
        return {"code": "invalid_dataset", "message": exc.description}, 400
    except EvaluationMaxConcurrentRunsError as exc:
        return {"code": "too_many_evaluation_runs", "message": exc.description}, 429
    except NoPermissionError as exc:
        return {"code": "forbidden", "message": str(exc)}, 403
    except ValueError as exc:
        # Upstream's own refusals when admitting a run, e.g. an Agent with no published version.
        return {"code": "evaluation_refused", "message": str(exc)}, 400


def _agent_app_id(context: RequestContext, agent_id: UUID) -> str:
    try:
        return application_services().agent_tracing_configs.resolve_app_id(context, str(agent_id))
    except AgentAppNotFoundError as error:
        raise NotFound("Agent not found") from error


# ---- case set -----------------------------------------------------------------------------------


@console_ns.route("/agent/<uuid:agent_id>/eval-cases")
class StaffOSAgentEvalCases(Resource):
    @console_ns.doc("staffos_agent_eval_cases")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID):
        return _guarded(
            lambda: ({"data": evals.list_cases(tenant_id=context.active_workspace_id, agent_id=str(agent_id))}, 200)
        )

    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_TEST_AND_RUN, AgentId())])
    def post(self, context: RequestContext, agent_id: UUID):
        return _guarded(
            lambda: (
                evals.create_case(
                    tenant_id=context.active_workspace_id,
                    agent_id=str(agent_id),
                    account_id=context.account_id,
                    payload=_body(evals.CasePayload),
                ),
                201,
            )
        )


@console_ns.route("/agent/<uuid:agent_id>/eval-cases/<uuid:case_id>")
class StaffOSAgentEvalCase(Resource):
    @console_ns.doc("staffos_agent_eval_case")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_TEST_AND_RUN, AgentId())])
    def post(self, context: RequestContext, agent_id: UUID, case_id: UUID):
        return _guarded(
            lambda: (
                evals.update_case(
                    tenant_id=context.active_workspace_id,
                    agent_id=str(agent_id),
                    case_id=str(case_id),
                    payload=_body(evals.CasePayload),
                ),
                200,
            )
        )

    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_TEST_AND_RUN, AgentId())])
    def delete(self, context: RequestContext, agent_id: UUID, case_id: UUID):
        def run() -> Reply:
            evals.delete_case(tenant_id=context.active_workspace_id, agent_id=str(agent_id), case_id=str(case_id))
            return {"result": "success"}, 200

        return _guarded(run)


@console_ns.route("/agent/<uuid:agent_id>/eval-cases/from-message/<uuid:message_id>")
class StaffOSAgentEvalCaseFromMessage(Resource):
    @console_ns.doc("staffos_agent_eval_case_from_message")
    @console_account_admission(
        rbac_checks=[
            RBACCheck(RBACPermission.AGENT_LOG_MANAGE, AgentId()),
            RBACCheck(RBACPermission.AGENT_TEST_AND_RUN, AgentId()),
        ]
    )
    def post(self, context: RequestContext, agent_id: UUID, message_id: UUID):
        return _guarded(
            lambda: (
                evals.case_from_message(
                    tenant_id=context.active_workspace_id,
                    agent_id=str(agent_id),
                    app_id=_agent_app_id(context, agent_id),
                    message_id=str(message_id),
                    account_id=context.account_id,
                    keep_answer=_body(_FromMessagePayload).keep_answer,
                ),
                201,
            )
        )


# ---- repeated runs ------------------------------------------------------------------------------


@console_ns.route("/agent/<uuid:agent_id>/eval-groups")
class StaffOSAgentEvalGroups(Resource):
    @console_ns.doc("staffos_agent_eval_groups")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID):
        return _guarded(
            lambda: ({"data": evals.list_groups(tenant_id=context.active_workspace_id, agent_id=str(agent_id))}, 200)
        )

    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_TEST_AND_RUN, AgentId())])
    def post(self, context: RequestContext, agent_id: UUID):
        return _guarded(
            lambda: (
                evals.start_group(
                    tenant_id=context.active_workspace_id,
                    agent_id=str(agent_id),
                    account_id=context.account_id,
                    payload=_body(evals.GroupPayload),
                ),
                201,
            )
        )


@console_ns.route("/agent/<uuid:agent_id>/eval-groups/<uuid:group_id>")
class StaffOSAgentEvalGroup(Resource):
    @console_ns.doc("staffos_agent_eval_group")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID, group_id: UUID):
        return _guarded(
            lambda: (
                evals.group_detail(
                    tenant_id=context.active_workspace_id, agent_id=str(agent_id), group_id=str(group_id)
                ),
                200,
            )
        )


@console_ns.route("/agent/<uuid:agent_id>/eval-groups/compare")
class StaffOSAgentEvalGroupCompare(Resource):
    @console_ns.doc("staffos_agent_eval_group_compare", params={"base": "group id", "head": "group id"})
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID):
        base = request.args.get("base", "")
        head = request.args.get("head", "")
        try:
            base_id, head_id = str(UUID(base)), str(UUID(head))
        except ValueError:
            return {"code": "invalid_request", "message": "base and head must be repeated evaluation ids."}, 400
        return _guarded(
            lambda: (
                evals.compare_groups(
                    tenant_id=context.active_workspace_id, agent_id=str(agent_id), base_id=base_id, head_id=head_id
                ),
                200,
            )
        )


# ---- run limits ---------------------------------------------------------------------------------


@console_ns.route("/agent/<uuid:agent_id>/run-limits")
class StaffOSAgentRunLimits(Resource):
    @console_ns.doc("staffos_agent_run_limits")
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.AGENT_MONITOR, AgentId())])
    def get(self, context: RequestContext, agent_id: UUID):
        def run() -> Reply:
            evals.require_agent(tenant_id=context.active_workspace_id, agent_id=str(agent_id))
            return limits.read(tenant_id=context.active_workspace_id, agent_id=str(agent_id)), 200

        return _guarded(run)

    @console_account_admission(allowed_roles=_EDIT_ROLES, rbac_checks=[RBACCheck(RBACPermission.AGENT_EDIT, AgentId())])
    def post(self, context: RequestContext, agent_id: UUID):
        def run() -> Reply:
            evals.require_agent(tenant_id=context.active_workspace_id, agent_id=str(agent_id))
            return (
                limits.write(
                    tenant_id=context.active_workspace_id,
                    agent_id=str(agent_id),
                    account_id=context.account_id,
                    payload=_body(limits.LimitsPayload),
                ),
                200,
            )

        return _guarded(run)
