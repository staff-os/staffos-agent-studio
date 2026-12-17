"""Managed Agents endpoints for the console.

Thin by design: parse, delegate to ``staffos.managed.api_service``, dump. The transaction
boundary and the state machine both live there -- see that module's docstring for why dispatch
has to happen after commit, which is the one ordering a controller could get wrong here.

Paths sit under ``/console/api/staffos`` rather than the enterprise blueprint's own prefix for
the reasons ``console_api.py`` records: the frontend's existing HTTP client reaches them with
its auth, refresh and error handling already wired, and ``_LICENSE_GATED_SURFACES`` already
gates the prefix.

The public API surface -- token-authenticated, off the console prefix, versioned -- is a
separate mount over the same service layer (``public_api.py``), and the request shapes both
accept live in ``managed_schemas.py`` so that neither can drift from the other. Nothing here
should grow logic that would then have to be written twice.
"""

from functools import wraps

from flask import Response, request, stream_with_context
from flask_restx import Resource

from configs import dify_config
from controllers.common.schema import register_schema_models
from controllers.console.wraps import (
    account_initialization_required,
    model_validate,
    setup_required,
    with_current_tenant_id,
)
from controllers.staffos.console_api import console_ns
from controllers.staffos.managed_schemas import (
    MAX_PAGE_SIZE,
    CreateSessionPayload,
    SendEventsPayload,
    UpdateSessionPayload,
    error_response,
    int_arg,
)
from libs.login import login_required
from staffos.managed.api_service import ManagedAgentsApi
from staffos.managed.errors import ManagedAgentsError

register_schema_models(console_ns, CreateSessionPayload, UpdateSessionPayload, SendEventsPayload)


def managed_agents_required(handler):
    """Serve 404 while the surface is switched off.

    404 rather than 403: a deployment that has not enabled Managed Agents should look like one
    that does not have the feature at all, which is also what the frontend's empty-state path
    already handles. The tables exist regardless -- see ``staffos/managed/models.py`` for why
    schema does not follow the switch.
    """

    @wraps(handler)
    def wrapper(*args, **kwargs):
        if not dify_config.STAFFOS_MANAGED_AGENTS_ENABLED:
            return {"reason": "not_found", "message": "managed agents is not enabled"}, 404
        return handler(*args, **kwargs)

    return wrapper


@console_ns.route("/managed/sessions")
class StaffOSManagedSessions(Resource):
    @console_ns.doc("staffos_managed_list_sessions")
    @console_ns.doc(description="List managed agent sessions in the current workspace.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedAgentsApi.list_sessions(
                tenant_id=current_tenant_id,
                agent_id=request.args.get("agent_id"),
                status=request.args.get("status"),
                include_archived=request.args.get("include_archived") == "true",
                after=request.args.get("after"),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_create_session")
    @console_ns.doc(description="Create a managed agent session, optionally starting it.")
    @console_ns.expect(console_ns.models[CreateSessionPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(CreateSessionPayload)
    @managed_agents_required
    def post(self, args: CreateSessionPayload, current_tenant_id: str):
        try:
            return ManagedAgentsApi.create_session(
                tenant_id=current_tenant_id,
                agent_id=args.agent_id,
                agent_config_version_id=args.agent_config_version_id,
                environment_id=args.environment_id,
                title=args.title,
                metadata=args.metadata,
                budget=args.budget,
                initial_events=args.initial_events,
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/sessions/<uuid:session_id>")
class StaffOSManagedSession(Resource):
    @console_ns.doc("staffos_managed_get_session")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.get_session(tenant_id=current_tenant_id, session_id=str(session_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_update_session")
    @console_ns.expect(console_ns.models[UpdateSessionPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(UpdateSessionPayload)
    @managed_agents_required
    def post(self, args: UpdateSessionPayload, current_tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.update_session(
                tenant_id=current_tenant_id,
                session_id=str(session_id),
                title=args.title,
                metadata=args.metadata,
                budget=args.budget,
                clear_budget=args.clear_budget,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/sessions/<uuid:session_id>/events")
class StaffOSManagedSessionEvents(Resource):
    @console_ns.doc("staffos_managed_list_events")
    @console_ns.doc(description="Replay a session's event history from a cursor.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, session_id):
        limit = max(1, min(int_arg("limit", 100), MAX_PAGE_SIZE))
        try:
            return ManagedAgentsApi.list_events(
                tenant_id=current_tenant_id,
                session_id=str(session_id),
                after=int_arg("after", 0),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_send_events")
    @console_ns.doc(description="Send user events to a session. 409 while a turn is running.")
    @console_ns.expect(console_ns.models[SendEventsPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(SendEventsPayload)
    @managed_agents_required
    def post(self, args: SendEventsPayload, current_tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.send_events(
                tenant_id=current_tenant_id, session_id=str(session_id), events=args.events
            ), 202
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/sessions/<uuid:session_id>/events/stream")
class StaffOSManagedSessionEventStream(Resource):
    @console_ns.doc("staffos_managed_stream_events")
    @console_ns.doc(description="Server-sent events for one session, resumable with Last-Event-ID.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, session_id):
        # Last-Event-ID is the standard SSE resume header; the query parameter is the explicit
        # form for clients that cannot set headers. Both carry the same cursor the listing
        # endpoint returns, so a client can switch between polling and streaming freely.
        header_cursor = request.headers.get("Last-Event-ID")
        after = int_arg("after", int(header_cursor) if header_cursor and header_cursor.isdigit() else 0)

        try:
            ManagedAgentsApi.get_session(tenant_id=current_tenant_id, session_id=str(session_id))
        except ManagedAgentsError as exc:
            return error_response(exc)

        def generate():
            import json

            for event in ManagedAgentsApi.iter_events(
                tenant_id=current_tenant_id, session_id=str(session_id), after=after
            ):
                yield f"id: {event['seq']}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            # Without these a reverse proxy will buffer the stream and the client sees nothing
            # until the turn ends, which defeats the point of streaming it.
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )


@console_ns.route("/managed/sessions/<uuid:session_id>/cancel")
class StaffOSManagedSessionCancel(Resource):
    @console_ns.doc("staffos_managed_cancel_session")
    @console_ns.doc(description="Stop the running turn. 200 when nothing was running.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def post(self, current_tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.cancel_session(tenant_id=current_tenant_id, session_id=str(session_id))
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/sessions/<uuid:session_id>/archive")
class StaffOSManagedSessionArchive(Resource):
    @console_ns.doc("staffos_managed_archive_session")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def post(self, current_tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.archive_session(tenant_id=current_tenant_id, session_id=str(session_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)
