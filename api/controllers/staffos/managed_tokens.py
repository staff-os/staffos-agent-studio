"""Console endpoints for minting and revoking public-API tokens.

These are on the console surface, authenticated by a signed-in operator, because the alternative
is a chicken-and-egg: a token cannot be the only way to get a token. Everything a token then
*does* lives on the public surface (``public_api.py``); nothing here is reachable with one.

Minting and revoking are gated on workspace admin or owner. A token grants every Managed Agents
capability in the workspace to whoever holds the string, which is a larger grant than any single
endpoint a member can reach, so it is not a member's to hand out. Listing is left open to any
member -- knowing that four tokens exist and when they were last used is what makes an unused
one noticeable, and the listing carries no secret.
"""

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field
from werkzeug.exceptions import Forbidden

from controllers.common.schema import register_schema_models
from controllers.console.wraps import (
    account_initialization_required,
    model_validate,
    setup_required,
    with_current_tenant_id,
    with_current_user_id,
)
from controllers.staffos.console_api import console_ns
from controllers.staffos.managed_schemas import error_response
from controllers.staffos.managed_sessions import managed_agents_required
from libs.login import current_user, login_required
from staffos.managed.api_service import ManagedTokensApi
from staffos.managed.errors import ManagedAgentsError


class CreateTokenPayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    #: Days until the token stops working. Omitted means it does not expire -- see
    #: ``staffos/managed/token_service.py`` for why that is the default rather than a policy
    #: every caller discovers by outage. Capped at ten years, which is not a security control
    #: but a typo guard: nobody means 36500 days when they type it.
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


register_schema_models(console_ns, CreateTokenPayload)


def _admin_required() -> None:
    if not current_user.is_admin_or_owner:
        raise Forbidden("minting a workspace token requires admin or owner")


@console_ns.route("/managed/tokens")
class StaffOSManagedTokens(Resource):
    @console_ns.doc("staffos_managed_list_tokens")
    @console_ns.doc(description="List the workspace's public-API tokens. Never returns a secret.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def get(self, current_tenant_id: str):
        try:
            return ManagedTokensApi.list(
                tenant_id=current_tenant_id,
                include_revoked=request.args.get("include_revoked") == "true",
            ), 200
        except ManagedAgentsError as exc:
            return error_response(exc)

    @console_ns.doc("staffos_managed_create_token")
    @console_ns.doc(description="Mint a token. The plaintext is in this response and nowhere else.")
    @console_ns.expect(console_ns.models[CreateTokenPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user_id
    @model_validate(CreateTokenPayload)
    @managed_agents_required
    def post(self, args: CreateTokenPayload, current_tenant_id: str, current_user_id: str):
        _admin_required()
        try:
            return ManagedTokensApi.create(
                tenant_id=current_tenant_id,
                name=args.name,
                created_by=current_user_id,
                expires_in_days=args.expires_in_days,
            ), 201
        except ManagedAgentsError as exc:
            return error_response(exc)


@console_ns.route("/managed/tokens/<uuid:token_id>/revoke")
class StaffOSManagedTokenRevoke(Resource):
    @console_ns.doc("staffos_managed_revoke_token")
    @console_ns.doc(description="Stop a token working. The row is kept, so the audit trail survives.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @managed_agents_required
    def post(self, current_tenant_id: str, token_id):
        _admin_required()
        try:
            return ManagedTokensApi.revoke(tenant_id=current_tenant_id, token_id=str(token_id)), 200
        except ManagedAgentsError as exc:
            return error_response(exc)
