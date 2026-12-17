"""Reverse confirmation channel for the StaffOS Sandbox Gateway.

The gateway runs one container per Agent Binding and has to decide, eventually, what to do with
containers nobody has touched in a week. It cannot answer that on its own: "idle" is the only
signal it has, and an idle sandbox is equally likely to belong to a Binding Dify has deleted and
to a user who is on holiday. Guessing wrong in one direction wastes disk; guessing wrong in the
other deletes somebody's Home.

Dify holds the Binding rows, so Dify is asked. The gateway sends the sandbox ids it is considering
and this answers one status per id. Only ``retired`` and ``unknown`` let the gateway act, and the
gateway applies its own age threshold on top -- see
``staffos-sandbox-gateway/internal/sandbox/reclaim.go`` and docs/staffos/sandbox-gateway-design.md §11.

``resolve_refs`` takes its Session rather than reaching for ``db.session`` so the query itself can
be tested against the full-schema SQLite database the unit tests build, instead of a mock that
would agree with whatever the code does.

Three tables are consulted, not one. The Enterprise backend allocates a Binding and its Workspace
as one coupled physical sandbox (``ExecutionBindingAllocation(binding_ref=sandbox_id,
workspace_ref=sandbox_id)``), so the same id can appear as ``AgentWorkspaceBinding.backend_binding_ref``
or as ``AgentWorkspace.backend_workspace_ref``. A row that is ACTIVE in either table keeps the
sandbox alive; reading only one of them would report a live Workspace as abandoned.

The third is ``staffos_managed_sessions``. A managed session holds a sandbox of its own and has
no Binding row at all, so before it was consulted here every one of them answered ``unknown`` --
which is what the gateway reclaims after its idle threshold. A long-running session that went
quiet over a weekend would have lost its Home. The query lives in
``staffos.managed.session_service`` rather than here, with the rest of that resource's SQL.
"""

from flask_restx import Resource
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from controllers.common.schema import register_schema_models
from controllers.console.wraps import model_validate
from controllers.inner_api.wraps import inner_api_only
from controllers.staffos import staffos_ns
from extensions.ext_database import db
from models.agent import AgentWorkingResourceStatus, AgentWorkspace, AgentWorkspaceBinding
from staffos.managed.session_service import ManagedSessionService

# Bounds one request so a host holding hundreds of sandboxes cannot turn into an unbounded IN
# clause. The gateway batches to the same number.
MAX_REFS_PER_REQUEST = 200

STATUS_ACTIVE = "active"
STATUS_RETIRED = "retired"
STATUS_UNKNOWN = "unknown"


class SandboxBindingResolvePayload(BaseModel):
    refs: list[str] = Field(default_factory=list, max_length=MAX_REFS_PER_REQUEST)


register_schema_models(staffos_ns, SandboxBindingResolvePayload)


def resolve_refs(session: Session, refs: list[str]) -> dict[str, str]:
    """Map each ref to active, retired or unknown.

    Unknown means no row mentions the ref at all. That is deliberately not the same as retired:
    a sandbox created seconds ago has no row yet either, which is why the gateway may only act on
    unknown after its own idle threshold has passed.
    """
    # Anything not found below stays unknown, so a ref that reaches neither query still gets an
    # answer. The gateway rejects a response with gaps in it.
    resolved: dict[str, str] = dict.fromkeys(refs, STATUS_UNKNOWN)

    queries = (
        select(AgentWorkspaceBinding.backend_binding_ref, AgentWorkspaceBinding.status).where(
            AgentWorkspaceBinding.backend_binding_ref.in_(refs)
        ),
        select(AgentWorkspace.backend_workspace_ref, AgentWorkspace.status).where(
            AgentWorkspace.backend_workspace_ref.in_(refs)
        ),
    )
    for query in queries:
        for ref, status in session.execute(query).all():
            if resolved.get(ref) == STATUS_ACTIVE:
                # An ACTIVE row anywhere wins: the sandbox is still in use.
                continue
            resolved[ref] = STATUS_ACTIVE if status == AgentWorkingResourceStatus.ACTIVE else STATUS_RETIRED

    for ref, live in ManagedSessionService.sandbox_ref_status(session=session, refs=refs).items():
        if resolved.get(ref) == STATUS_ACTIVE:
            continue
        resolved[ref] = STATUS_ACTIVE if live else STATUS_RETIRED
    return resolved


@staffos_ns.route("/sandbox-bindings/resolve")
class StaffOSSandboxBindingResolve(Resource):
    @inner_api_only
    @staffos_ns.doc("resolve_sandbox_bindings")
    @staffos_ns.doc(description="Report whether each sandbox id still belongs to a live Agent Binding or Workspace.")
    @staffos_ns.expect(staffos_ns.models[SandboxBindingResolvePayload.__name__])
    @staffos_ns.doc(
        responses={
            200: "One status per requested ref",
            400: "Too many refs in one request",
            401: "Unauthorized - invalid inner API key",
        }
    )
    @model_validate(SandboxBindingResolvePayload)
    def post(self, args: SandboxBindingResolvePayload):
        refs = [ref for ref in args.refs if ref]
        if not refs:
            return {"bindings": {}}, 200
        if len(refs) > MAX_REFS_PER_REQUEST:
            return {"message": f"at most {MAX_REFS_PER_REQUEST} refs per request"}, 400

        return {"bindings": resolve_refs(db.session(), refs)}, 200
