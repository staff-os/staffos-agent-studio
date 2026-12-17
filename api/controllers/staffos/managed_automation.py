"""Console endpoints for cron triggers and outbound webhooks.

Triggers also exist on the public API (``public_api.py``) -- an integration scheduling its own
job is the point of having them. Webhooks do not, and that asymmetry is deliberate: registering
one mints a signing secret and points a signed feed of a workspace's session activity at a URL of
the caller's choosing. A token that could do that would turn "read this workspace's sessions" into
"send this workspace's sessions anywhere", so it stays an operator action, gated on admin or
owner like token minting is.
"""

from flask_restx import Resource
from werkzeug.exceptions import Forbidden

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
    CreateTriggerPayload,
    CreateWebhookPayload,
    UpdateTriggerPayload,
    UpdateWebhookPayload,
    error_response,
    int_arg,
)
from controllers.staffos.managed_sessions import managed_agents_required
from libs.login import current_user, login_required
from staffos.managed.api_service import ManagedTriggersApi, ManagedWebhooksApi
from staffos.managed.errors import ManagedAgentsError

register_schema_models(
    console_ns,
    CreateTriggerPayload,
    UpdateTriggerPayload,
    CreateWebhookPayload,
    UpdateWebhookPayload,
)


def _admin_required() -> None:
    if not current_user.is_admin_or_owner:
        raise Forbidden("managing webhook endpoints requires admin or owner")


# --------------------------------------------------------------------------- triggers


@console_ns.route("/managed/triggers")
class StaffOSManagedTriggers(Resource):
    @console_ns.doc("staffos_managed_list_triggers")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str):
        limit = max(1, min(int_arg("limit", 20), MAX_PAGE_SIZE))
        try:
            return ManagedTriggersApi.list(tenant_id=current_tenant_id, limit=limit), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_create_trigger")
    @console_ns.doc(description="Schedule a managed session. Every firing creates a new one.")
    @console_ns.expect(console_ns.models[CreateTriggerPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(CreateTriggerPayload)
    @managed_agents_required
    def post(self, args: CreateTriggerPayload, current_tenant_id: str):
        try:
            return ManagedTriggersApi.create(
                tenant_id=current_tenant_id,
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


@console_ns.route("/managed/triggers/<uuid:trigger_id>")
class StaffOSManagedTrigger(Resource):
    @console_ns.doc("staffos_managed_get_trigger")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.get(tenant_id=current_tenant_id, trigger_id=str(trigger_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_update_trigger")
    @console_ns.expect(console_ns.models[UpdateTriggerPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(UpdateTriggerPayload)
    @managed_agents_required
    def post(self, args: UpdateTriggerPayload, current_tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.update(
                tenant_id=current_tenant_id,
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

    @console_ns.doc("staffos_managed_delete_trigger")
    @console_ns.doc(description="Remove a schedule. The sessions it already created are untouched.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def delete(self, current_tenant_id: str, trigger_id):
        try:
            return ManagedTriggersApi.delete(tenant_id=current_tenant_id, trigger_id=str(trigger_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)


# --------------------------------------------------------------------------- webhooks


@console_ns.route("/managed/webhooks")
class StaffOSManagedWebhooks(Resource):
    @console_ns.doc("staffos_managed_list_webhooks")
    @console_ns.doc(description="List the workspace's webhook endpoints. Never returns a secret.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str):
        try:
            return ManagedWebhooksApi.list(tenant_id=current_tenant_id), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_create_webhook")
    @console_ns.doc(description="Register an endpoint. The signing secret is in this response and nowhere else.")
    @console_ns.expect(console_ns.models[CreateWebhookPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(CreateWebhookPayload)
    @managed_agents_required
    def post(self, args: CreateWebhookPayload, current_tenant_id: str):
        _admin_required()
        try:
            return ManagedWebhooksApi.create(
                tenant_id=current_tenant_id, name=args.name, url=args.url, event_types=args.event_types
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/webhooks/<uuid:webhook_id>")
class StaffOSManagedWebhook(Resource):
    @console_ns.doc("staffos_managed_get_webhook")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str, webhook_id):
        try:
            return ManagedWebhooksApi.get(tenant_id=current_tenant_id, webhook_id=str(webhook_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_update_webhook")
    @console_ns.expect(console_ns.models[UpdateWebhookPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @model_validate(UpdateWebhookPayload)
    @managed_agents_required
    def post(self, args: UpdateWebhookPayload, current_tenant_id: str, webhook_id):
        _admin_required()
        try:
            return ManagedWebhooksApi.update(
                tenant_id=current_tenant_id,
                webhook_id=str(webhook_id),
                name=args.name,
                url=args.url,
                event_types=args.event_types,
                enabled=args.enabled,
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_delete_webhook")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def delete(self, current_tenant_id: str, webhook_id):
        _admin_required()
        try:
            return ManagedWebhooksApi.delete(tenant_id=current_tenant_id, webhook_id=str(webhook_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)
