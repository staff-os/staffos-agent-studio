"""The token-authenticated Managed Agents API, at ``<STAFFOS_API_URL_PREFIX>/v1/managed``.

This is the surface a third party integrates against: a bearer token, a versioned path, and the
same resources the console already drives. The handlers are deliberately the thinnest thing that
can work, because the interesting parts are all somewhere else -- ``staffos.managed.api_service``
owns the transaction, ``session_service`` owns the state machine, and ``managed_schemas.py``
owns the payload shapes, which the console controllers import from the same place. Two mounts
over one contract is the point; two implementations of it would be the bug.

**It is a namespace on the existing enterprise blueprint, not a new blueprint.** That is worth a
sentence because the alternative looks tidier: the enterprise blueprint is already mounted off
upstream's prefixes, already carries the enterprise prefix an operator can move, and -- the
load-bearing part -- is already *not* in ``ext_login``'s list of blueprints to authenticate. A
new blueprint would need its own registration, its own CORS decision and its own entry in that
reasoning, in exchange for a path we can get from ``path="/v1/managed"``.

**Why ``/v1/managed`` and not the console's paths.** The console surface is free to change with
the frontend that calls it; this one is a promise to people who are not in the room, and
versioning the path is how the first surface stays free. The ``managed`` segment is the draft's
(§5.3) and is kept even though the enterprise prefix already rules out the collision it was
written for: ``sessions`` and ``environments`` are generic enough that claiming them unqualified
would make the next public resource on this blueprint somebody's problem.

**On the rate limits.** Per tenant, counted in a Redis sliding window shared across api replicas,
at Anthropic's published figures (see the config). They are applied after authentication, so a
caller presenting a bad token is not billed against a tenant's allowance -- which also means an
anonymous flood costs one indexed lookup per request and is not shaped here. That is the edge's
job, and pretending otherwise by adding a per-IP bucket in front would only move the same
unbounded work to Redis.
"""

from functools import wraps

from flask import Response, request, stream_with_context
from flask_restx import Namespace, Resource

from configs import dify_config
from controllers.common.schema import register_schema_models
from controllers.console.wraps import model_validate
from controllers.staffos.managed_schemas import (
    MAX_PAGE_SIZE,
    CreateEnvironmentPayload,
    CreateSessionPayload,
    CreateTriggerPayload,
    SendEventsPayload,
    UpdateEnvironmentPayload,
    UpdateSessionPayload,
    UpdateTriggerPayload,
    error_response,
    int_arg,
)
from libs.helper import RateLimiter
from staffos.managed.api_service import (
    ManagedAgentsApi,
    ManagedEnvironmentsApi,
    ManagedTokensApi,
    ManagedTriggersApi,
)
from staffos.managed.errors import InvalidTokenError, ManagedAgentsError, RateLimitedError

public_ns = Namespace(
    "staffos_public",
    description="Managed Agents, authenticated with a workspace token.",
    path="/v1/managed",
)

register_schema_models(
    public_ns,
    CreateSessionPayload,
    UpdateSessionPayload,
    SendEventsPayload,
    CreateEnvironmentPayload,
    UpdateEnvironmentPayload,
    CreateTriggerPayload,
    UpdateTriggerPayload,
)

_WINDOW_SECONDS = 60


def _bearer() -> str:
    """Pull the token out of ``Authorization``. Anything else is treated as absent.

    ``Bearer`` is matched case-insensitively because the header's scheme token is defined that
    way and some HTTP clients normalise it; the token itself is taken exactly as sent.
    """
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def token_required(handler):
    """Authenticate the request and hand the tenant to the handler.

    404 while the surface is off, for the reason ``managed_agents_required`` gives: a deployment
    without the feature should look like one that never had it, rather than advertising a
    disabled endpoint to anybody who probes for it.
    """

    @wraps(handler)
    def wrapper(*args, **kwargs):
        if not (dify_config.STAFFOS_MANAGED_PUBLIC_API_ENABLED and dify_config.STAFFOS_MANAGED_AGENTS_ENABLED):
            return {"reason": "not_found", "message": "the managed agents api is not enabled"}, 404
        try:
            tenant_id = ManagedTokensApi.authenticate(plaintext=_bearer())
        except InvalidTokenError as exc:
            # The WWW-Authenticate header that makes this a well-formed 401 rides on the error
            # itself, so it cannot be forgotten here or on any other surface serving it.
            return error_response(exc)
        return handler(*args, tenant_id=tenant_id, **kwargs)

    return wrapper


def rate_limited(*, write: bool):
    """Count this request against the tenant's per-minute allowance.

    Applied under ``token_required`` so ``tenant_id`` is already resolved. A configured limit of
    0 turns the bucket off entirely rather than setting it to zero requests -- the limiter treats
    a maximum of 0 as "always over", which would take the surface down instead of opening it.
    """

    def decorate(handler):
        @wraps(handler)
        def wrapper(*args, tenant_id: str, **kwargs):
            limit = (
                dify_config.STAFFOS_MANAGED_API_RATE_LIMIT_WRITE
                if write
                else dify_config.STAFFOS_MANAGED_API_RATE_LIMIT_READ
            )
            if limit > 0:
                bucket = "write" if write else "read"
                limiter = RateLimiter(
                    prefix=f"staffos:managed:rl:{bucket}",
                    max_attempts=limit,
                    time_window=_WINDOW_SECONDS,
                )
                if limiter.is_rate_limited(tenant_id):
                    return error_response(
                        RateLimitedError(
                            f"more than {limit} {bucket} requests in a minute",
                            retry_after=limiter.seconds_until_available(tenant_id),
                        )
                    )
                limiter.increment_rate_limit(tenant_id)
            return handler(*args, tenant_id=tenant_id, **kwargs)

        return wrapper

    return decorate


# ------------------------------------------------------------------------------- sessions


@public_ns.route("/sessions")
class PublicManagedSessions(Resource):
    @public_ns.doc("public_list_sessions")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedAgentsApi.list_sessions(
                tenant_id=tenant_id,
                agent_id=request.args.get("agent_id"),
                status=request.args.get("status"),
                include_archived=request.args.get("include_archived") == "true",
                after=request.args.get("after"),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_create_session")
    @public_ns.expect(public_ns.models[CreateSessionPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(CreateSessionPayload)
    def post(self, args: CreateSessionPayload, tenant_id: str):
        try:
            return ManagedAgentsApi.create_session(
                tenant_id=tenant_id,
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


@public_ns.route("/sessions/<uuid:session_id>")
class PublicManagedSession(Resource):
    @public_ns.doc("public_get_session")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.get_session(tenant_id=tenant_id, session_id=str(session_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_update_session")
    @public_ns.expect(public_ns.models[UpdateSessionPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(UpdateSessionPayload)
    def post(self, args: UpdateSessionPayload, tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.update_session(
                tenant_id=tenant_id,
                session_id=str(session_id),
                title=args.title,
                metadata=args.metadata,
                budget=args.budget,
                clear_budget=args.clear_budget,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/sessions/<uuid:session_id>/events")
class PublicManagedSessionEvents(Resource):
    @public_ns.doc("public_list_events")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str, session_id):
        limit = max(1, min(int_arg("limit", 100), MAX_PAGE_SIZE))
        try:
            return ManagedAgentsApi.list_events(
                tenant_id=tenant_id,
                session_id=str(session_id),
                after=int_arg("after", 0),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_send_events")
    @public_ns.expect(public_ns.models[SendEventsPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(SendEventsPayload)
    def post(self, args: SendEventsPayload, tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.send_events(
                tenant_id=tenant_id, session_id=str(session_id), events=args.events
            ), 202
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/sessions/<uuid:session_id>/events/stream")
class PublicManagedSessionEventStream(Resource):
    @public_ns.doc("public_stream_events")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str, session_id):
        # One stream is one request against the allowance however long it stays open. That is
        # the right accounting: the limit exists to bound how often a caller asks the control
        # plane to do work, and a held-open stream asks once.
        header_cursor = request.headers.get("Last-Event-ID")
        after = int_arg("after", int(header_cursor) if header_cursor and header_cursor.isdigit() else 0)

        try:
            ManagedAgentsApi.get_session(tenant_id=tenant_id, session_id=str(session_id))
        except ManagedAgentsError as exc:
            return error_response(exc)

        def generate():
            import json

            for event in ManagedAgentsApi.iter_events(tenant_id=tenant_id, session_id=str(session_id), after=after):
                yield f"id: {event['seq']}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )


@public_ns.route("/sessions/<uuid:session_id>/cancel")
class PublicManagedSessionCancel(Resource):
    @public_ns.doc("public_cancel_session")
    @token_required
    @rate_limited(write=True)
    def post(self, tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.cancel_session(tenant_id=tenant_id, session_id=str(session_id))
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/sessions/<uuid:session_id>/archive")
class PublicManagedSessionArchive(Resource):
    @public_ns.doc("public_archive_session")
    @token_required
    @rate_limited(write=True)
    def post(self, tenant_id: str, session_id):
        try:
            return ManagedAgentsApi.archive_session(tenant_id=tenant_id, session_id=str(session_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


# --------------------------------------------------------------------------- environments


@public_ns.route("/environments")
class PublicManagedEnvironments(Resource):
    @public_ns.doc("public_list_environments")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedEnvironmentsApi.list(
                tenant_id=tenant_id,
                include_archived=request.args.get("include_archived") == "true",
                after=request.args.get("after"),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_create_environment")
    @public_ns.expect(public_ns.models[CreateEnvironmentPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(CreateEnvironmentPayload)
    def post(self, args: CreateEnvironmentPayload, tenant_id: str):
        try:
            return ManagedEnvironmentsApi.create(
                tenant_id=tenant_id,
                name=args.name,
                config=args.config,
                description=args.description,
                metadata=args.metadata,
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/environments/<uuid:environment_id>")
class PublicManagedEnvironment(Resource):
    @public_ns.doc("public_get_environment")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.get(tenant_id=tenant_id, environment_id=str(environment_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_update_environment")
    @public_ns.expect(public_ns.models[UpdateEnvironmentPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(UpdateEnvironmentPayload)
    def post(self, args: UpdateEnvironmentPayload, tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.update(
                tenant_id=tenant_id,
                environment_id=str(environment_id),
                name=args.name,
                description=args.description,
                config=args.config,
                metadata=args.metadata,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/environments/<uuid:environment_id>/archive")
class PublicManagedEnvironmentArchive(Resource):
    @public_ns.doc("public_archive_environment")
    @token_required
    @rate_limited(write=True)
    def post(self, tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.archive(tenant_id=tenant_id, environment_id=str(environment_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


# ------------------------------------------------------------------------------- triggers
#
# Webhooks are deliberately absent from this surface. Registering one mints a signing secret and
# points a signed feed of the workspace's session activity at a URL of the caller's choosing; a
# token that could do that would turn "read this workspace's sessions" into "send this
# workspace's sessions anywhere". They stay on the console, gated on admin -- see
# ``managed_automation.py``.


@public_ns.route("/triggers")
class PublicManagedTriggers(Resource):
    @public_ns.doc("public_list_triggers")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedTriggersApi.list(tenant_id=tenant_id, after=request.args.get("after"), limit=limit), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_create_trigger")
    @public_ns.expect(public_ns.models[CreateTriggerPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(CreateTriggerPayload)
    def post(self, args: CreateTriggerPayload, tenant_id: str):
        try:
            return ManagedTriggersApi.create(
                tenant_id=tenant_id,
                name=args.name,
                agent_id=args.agent_id,
                cron_expression=args.cron_expression,
                events=args.events,
                timezone=args.timezone,
                agent_config_version_id=args.agent_config_version_id,
                environment_id=args.environment_id,
                budget=args.budget,
                metadata=args.metadata,
                enabled=args.enabled,
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@public_ns.route("/triggers/<uuid:trigger_id>")
class PublicManagedTrigger(Resource):
    @public_ns.doc("public_get_trigger")
    @token_required
    @rate_limited(write=False)
    def get(self, tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.get(tenant_id=tenant_id, trigger_id=str(trigger_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_update_trigger")
    @public_ns.expect(public_ns.models[UpdateTriggerPayload.__name__])
    @token_required
    @rate_limited(write=True)
    @model_validate(UpdateTriggerPayload)
    def post(self, args: UpdateTriggerPayload, tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.update(
                tenant_id=tenant_id,
                trigger_id=str(trigger_id),
                name=args.name,
                cron_expression=args.cron_expression,
                timezone=args.timezone,
                events=args.events,
                budget=args.budget,
                metadata=args.metadata,
                enabled=args.enabled,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @public_ns.doc("public_delete_trigger")
    @token_required
    @rate_limited(write=True)
    def delete(self, tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.delete(tenant_id=tenant_id, trigger_id=str(trigger_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)
