"""Environment endpoints for the console.

Thin, like ``managed_sessions.py`` and for the same reasons: parse, delegate, dump. What an
environment may declare is deployment policy and lives in ``staffos/managed/environment_spec.py``,
which is also what decides whether a request is a 400 -- there is no validation here beyond the
shape of the HTTP body itself.

``config`` is passed through as an opaque dict rather than typed here. The spec model is the one
place that knows the vocabulary, and declaring it twice would mean a field could be accepted by
one and rejected by the other.
"""

from flask import request
from flask_restx import Resource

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
    CreateEnvironmentPayload,
    UpdateEnvironmentPayload,
    error_response,
    int_arg,
)
from controllers.staffos.managed_sessions import managed_agents_required
from libs.login import login_required
from staffos.managed.api_service import ManagedEnvironmentsApi
from staffos.managed.errors import ManagedAgentsError

register_schema_models(console_ns, CreateEnvironmentPayload, UpdateEnvironmentPayload)


@console_ns.route("/managed/environments")
class StaffOSManagedEnvironments(Resource):
    @console_ns.doc("staffos_managed_list_environments")
    @console_ns.doc(description="List sandbox environments in the current workspace.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedEnvironmentsApi.list(
                tenant_id=current_tenant_id,
                include_archived=request.args.get("include_archived") == "true",
                after=request.args.get("after"),
                limit=limit,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_create_environment")
    @console_ns.doc(description="Register a sandbox environment. 400 when the declaration exceeds deployment policy.")
    @console_ns.expect(console_ns.models[CreateEnvironmentPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(CreateEnvironmentPayload)
    @managed_agents_required
    def post(self, args: CreateEnvironmentPayload, current_tenant_id: str):
        try:
            return ManagedEnvironmentsApi.create(
                tenant_id=current_tenant_id,
                name=args.name,
                description=args.description,
                config=args.config,
                metadata=args.metadata,
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/environments/policy")
class StaffOSManagedEnvironmentPolicy(Resource):
    """The deployment settings an environment is validated against.

    Reachable because the sibling route below takes a ``uuid`` converter, which ``policy`` can
    never match -- so this is not shadowing an environment whose id happens to be that word.

    Read-only and not tenant-scoped: it is one deployment's configuration, the same answer for
    every workspace. It still sits behind the same login and feature gate as its neighbours,
    because anybody it would answer can already create an environment and learn both lists from
    the 400s.
    """

    @console_ns.doc("staffos_managed_environment_policy")
    @console_ns.doc(description="Registered sandbox images and the deployment's egress allowlist.")
    @setup_required
    @login_required
    @account_initialization_required
    @managed_agents_required
    def get(self):
        try:
            return ManagedEnvironmentsApi.policy(), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/environments/<uuid:environment_id>")
class StaffOSManagedEnvironment(Resource):
    @console_ns.doc("staffos_managed_get_environment")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.get(tenant_id=current_tenant_id, environment_id=str(environment_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_update_environment")
    @console_ns.doc(description="Update an environment. The config replaces the stored one and is revalidated in full.")
    @console_ns.expect(console_ns.models[UpdateEnvironmentPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(UpdateEnvironmentPayload)
    @managed_agents_required
    def post(self, args: UpdateEnvironmentPayload, current_tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.update(
                tenant_id=current_tenant_id,
                environment_id=str(environment_id),
                name=args.name,
                description=args.description,
                config=args.config,
                metadata=args.metadata,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/environments/<uuid:environment_id>/archive")
class StaffOSManagedEnvironmentArchive(Resource):
    @console_ns.doc("staffos_managed_archive_environment")
    @console_ns.doc(description="Retire an environment. Running sessions keep running; new ones are refused.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def post(self, current_tenant_id: str, environment_id):
        try:
            return ManagedEnvironmentsApi.archive(tenant_id=current_tenant_id, environment_id=str(environment_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)
