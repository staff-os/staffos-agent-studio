"""Console endpoints for portal-access authorization, under ``/console/api/staffos/portal-access``.

Grants are managed per resource at ``/<apps|agents|skills|datasets>/<id>/grants``, and
``.../access`` tells the console which keys the signed-in person holds on one resource. The
resource access page works across resources: ``/resources`` lists what the person manages with the
grants on each, ``/grants/batch`` changes several at once, and ``/subjects/<user|org>/<id>/grants``
lists what one person or organization was granted. ``/<apps|agents>/<id>/webapp-access`` is who may
open the App's published web app (``staffos.portal_access.webapp``).

A blueprint of its own rather than routes on ``staffos_console``: that one follows
STAFFOS_EXTENSION_ENABLED, this one follows STAFFOS_PLATFORM_ENABLED, and a deployment with
the feature on and the extension layer off must still be able to manage grants. While the switch
is off the blueprint is not registered and every path here is a 404, which the frontend reads as
"portal-access is off".

Every request has already passed ``staffos.portal_access.guard``: the account is signed in and its
gateway session is live, and the identity it verified is available as ``identity.current()`` --
except for a local administrator (``staffos.portal_access.local_admin``), which has no portal
identity. Endpoints that need one answer it 403, not 401: the console reads a 401 as "signed out",
refreshes its token and asks again, and a local administrator would go round that forever. The
name ``"staffos_portal_access"`` is listed in ``extensions/ext_login.py`` and in the guard; renaming
it here turns every endpoint into a 401.

Thin on purpose (``scripts/lint_controller_sqlalchemy.py`` keeps queries out of controllers): the
rules live in ``staffos.portal_access.grants`` and ``directory``.
"""

from __future__ import annotations

from uuid import UUID

from flask import Blueprint, request
from flask_restx import Namespace, Resource
from sqlalchemy.orm import Session

from controllers.common.session import with_session
from controllers.console.wraps import account_initialization_required, setup_required, with_current_tenant_id
from libs.external_api import ExternalApi
from libs.login import current_account_with_tenant, login_required
from staffos import portal_access
from staffos.portal_access import catalog, directory, grants, webapp
from staffos.portal_access import guard as guards
from staffos.portal_access import identity as identities
from staffos.portal_access.gateway import GatewayRejectedError, GatewayUnavailableError
from staffos.portal_access.identity import GatewayCredentials, VerifiedIdentity
from staffos.portal_access.models import ResourceType
from staffos.portal_access.policy import can_create, can_manage, function_keys, keys_on
from staffos.portal_access.provisioning import sync_account_role

bp = Blueprint("staffos_portal_access", __name__, url_prefix="/console/api/staffos/portal-access")

api = ExternalApi(
    bp,
    version="1.0",
    title="StaffOS portal-access API",
    description="StaffOS Platform identity and resource grants. Not part of upstream Dify.",
)

ns = Namespace("staffos_portal_access", description="StaffOS Platform identity and resource grants", path="/")

# The path segment each resource type is addressed by.
_KINDS: dict[str, ResourceType] = {
    "apps": ResourceType.APP,
    "agents": ResourceType.AGENT,
    "skills": ResourceType.SKILL,
    "datasets": ResourceType.DATASET,
}
_KIND_OF: dict[ResourceType, str] = {resource_type: kind for kind, resource_type in _KINDS.items()}
_NOT_FOUND = ({"code": "not_found", "message": "Resource not found."}, 404)


def _caller() -> tuple[VerifiedIdentity, GatewayCredentials] | tuple[None, None]:
    identity = identities.current()
    credentials = identities.credentials_from(request)
    if identity is None or credentials is None:
        return None, None
    return identity, credentials


_NO_IDENTITY = ({"code": "no_portal_identity", "message": "No verified portal session."}, 403)


def _gateway_error(exc: Exception) -> tuple[dict[str, str], int]:
    if isinstance(exc, GatewayUnavailableError):
        return {"code": "portal_access_unavailable", "message": "The portal-access gateway is not reachable."}, 503
    return {"code": "portal_access_refused", "message": "The portal-access directory refused the request."}, 403


def _me(identity: VerifiedIdentity) -> dict[str, object]:
    return {
        "external_user_id": identity.external_user_id,
        "user_name": identity.user_name,
        "display_name": identity.display_name,
        "org_ids": sorted(identity.org_ids),
        "function_codes": sorted(identity.function_codes),
        "agent_keys": sorted(function_keys(identity)),
        "can_create_agent": can_create(identity),
        "expires_at": identity.expires_at.isoformat() if identity.expires_at else None,
    }


@ns.route("/status")
class PortalAccessStatus(Resource):
    def get(self):
        # Reachable only while the switch is on (see the module docstring), so ``enabled`` is fixed.
        # The web app's sign-in page reads the other one to explain why it was sent there.
        return {
            "enabled": True,
            "webapp_access_control": webapp.enforced(),
            "provider": portal_access.provider(),
        }, 200


@ns.route("/me")
class PortalAccessMe(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        return _me(identity), 200


@ns.route("/refresh-permissions")
class PortalAccessRefresh(Resource):
    """Pick up role changes made in portal-access now, rather than at the next portal sign-in."""

    @setup_required
    @login_required
    @account_initialization_required
    def post(self):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        try:
            refreshed = guards.client.refresh(credentials.session_id, credentials.user_agent)
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)
        if refreshed.external_user_id != identity.external_user_id:
            return _NO_IDENTITY
        identities.store(credentials, refreshed)
        account = current_account_with_tenant().account
        sync_account_role(account.id, refreshed)
        return _me(refreshed), 200


@ns.route("/directory/orgs")
class PortalAccessOrgs(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        try:
            orgs = directory.orgs(guards.client, credentials)
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)
        return {"data": [{"id": o.id, "name": o.name, "parent_id": o.parent_id} for o in orgs]}, 200


@ns.route("/directory/users")
class PortalAccessUsers(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        keyword = (request.args.get("keyword") or "")[:64]
        page = _int_arg("page", 1, minimum=1)
        size = _int_arg("size", directory.SEARCH_LIMIT, minimum=1, maximum=directory.SEARCH_LIMIT)
        try:
            users, total = directory.browse_users(
                guards.client, credentials, identity, keyword, page=page - 1, size=size
            )
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)
        return {
            "data": [{"id": u.id, "name": u.name, "user_name": u.user_name} for u in users],
            "total": total,
            "page": page,
            "size": size,
        }, 200


def _int_arg(name: str, default: int, *, minimum: int, maximum: int | None = None) -> int:
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default
    value = max(value, minimum)
    return min(value, maximum) if maximum is not None else value


def _resource(session: Session, tenant_id: str, kind: str, resource_id: UUID) -> grants.Resource | None:
    resource_type = _KINDS.get(kind)
    if resource_type is None:
        return None
    return grants.load_resource(session, tenant_id, resource_type, str(resource_id))


@ns.route("/<string:kind>/<uuid:resource_id>/grants")
class PortalAccessResourceGrants(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session, kind: str, resource_id: UUID):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        resource = _resource(session, current_tenant_id, kind, resource_id)
        if resource is None:
            return _NOT_FOUND
        account = current_account_with_tenant().account
        try:
            return grants.view(session, resource, account_id=account.id, identity=identity), 200
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status

    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    def put(self, current_tenant_id: str, session: Session, kind: str, resource_id: UUID):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        resource = _resource(session, current_tenant_id, kind, resource_id)
        if resource is None:
            return _NOT_FOUND
        body = request.get_json(silent=True) or {}
        account = current_account_with_tenant().account
        try:
            grants.replace(
                session,
                resource,
                account_id=account.id,
                identity=identity,
                credentials=credentials,
                client=guards.client,
                payload=body.get("grants"),
                expected_version=body.get("version") if isinstance(body.get("version"), str) else None,
            )
            return grants.view(session, resource, account_id=account.id, identity=identity), 200
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)


@ns.route("/<string:kind>/<uuid:resource_id>/access")
class PortalAccessResourceAccess(Resource):
    """What the signed-in person may do with one resource: the keys behind its buttons.

    Apps and agents carry these in their own payloads already (``rbac.my_permissions``); Skills do
    not, so their pages ask here. Unreachable resources are a 404, like everywhere else.
    """

    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session, kind: str, resource_id: UUID):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        resource = _resource(session, current_tenant_id, kind, resource_id)
        if resource is None:
            return _NOT_FOUND
        account = current_account_with_tenant().account
        held = keys_on(session, current_tenant_id, account.id, identity, resource.resource_type, resource.id)
        if not held:
            return _NOT_FOUND
        manage = can_manage(session, current_tenant_id, account.id, identity, resource.resource_type, resource.id)
        return {"permission_keys": sorted(held), "can_manage_access": manage}, 200


def _webapp_target(session: Session, tenant_id: str, kind: str, resource_id: UUID) -> webapp.Managed | None:
    resource_type = _KINDS.get(kind)
    if resource_type is None:
        return None
    return webapp.load(session, tenant_id, resource_type, str(resource_id))


@ns.route("/<string:kind>/<uuid:resource_id>/webapp-access")
class PortalAccessWebAppAccess(Resource):
    """Who may open the published web app of an App, or of an Agent's App. Apps and agents only."""

    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session, kind: str, resource_id: UUID):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        managed = _webapp_target(session, current_tenant_id, kind, resource_id)
        if managed is None:
            return _NOT_FOUND
        account = current_account_with_tenant().account
        try:
            return webapp.view(session, managed, account_id=account.id, identity=identity), 200
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status

    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    def put(self, current_tenant_id: str, session: Session, kind: str, resource_id: UUID):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        managed = _webapp_target(session, current_tenant_id, kind, resource_id)
        if managed is None:
            return _NOT_FOUND
        body = request.get_json(silent=True)
        account = current_account_with_tenant().account
        try:
            return webapp.replace(
                session,
                managed,
                account_id=account.id,
                identity=identity,
                credentials=credentials,
                client=guards.client,
                payload=body if isinstance(body, dict) else {},
            ), 200
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)


@ns.route("/resources")
class PortalAccessManagedResources(Resource):
    """The resources of one type whose access the signed-in person manages, with their grants."""

    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        resource_type = _KINDS.get(request.args.get("kind") or "")
        if resource_type is None:
            return {"code": "invalid_kind", "message": "kind must be apps, agents, skills or datasets."}, 400
        account = current_account_with_tenant().account
        page = _int_arg("page", 1, minimum=1)
        limit = _int_arg("limit", 20, minimum=1, maximum=catalog.MAX_PAGE_SIZE)
        items, total = catalog.managed_resources(
            session,
            current_tenant_id,
            account.id,
            identity,
            resource_type,
            keyword=request.args.get("keyword") or "",
            page=page,
            limit=limit,
        )
        return {
            "data": [
                {
                    "kind": _KIND_OF[item.resource_type],
                    "id": item.id,
                    "name": item.name,
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                    "grants": [g.to_dict() for g in item.grants],
                }
                for item in items
            ],
            "total": total,
            "page": page,
            "limit": limit,
        }, 200


def _targets(raw: object) -> list[tuple[ResourceType, str]] | None:
    if not isinstance(raw, list):
        return None
    targets: list[tuple[ResourceType, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        resource_type = _KINDS.get(str(item.get("kind") or ""))
        try:
            resource_id = str(UUID(str(item.get("id"))))
        except ValueError:
            return None
        if resource_type is None:
            return None
        targets.append((resource_type, resource_id))
    return targets


@ns.route("/grants/batch")
class PortalAccessBatchGrants(Resource):
    """The same grants added to, or taken off, several resources at once."""

    @setup_required
    @login_required
    @account_initialization_required
    @with_session
    @with_current_tenant_id
    def post(self, current_tenant_id: str, session: Session):
        identity, credentials = _caller()
        if identity is None or credentials is None:
            return _NO_IDENTITY
        body = request.get_json(silent=True) or {}
        targets = _targets(body.get("resources"))
        if targets is None:
            return {"code": "invalid_grants", "message": "resources must be a list of {kind, id}"}, 400
        account = current_account_with_tenant().account
        try:
            outcomes = grants.change_many(
                session,
                current_tenant_id,
                account_id=account.id,
                identity=identity,
                credentials=credentials,
                client=guards.client,
                targets=targets,
                add=grants.parse(body.get("grants") or []),
                remove=grants.parse_subjects(body.get("remove")),
            )
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status
        except (GatewayRejectedError, GatewayUnavailableError) as exc:
            return _gateway_error(exc)
        return {"results": [{**o.to_dict(), "kind": _KIND_OF[o.resource_type]} for o in outcomes]}, 200


@ns.route("/subjects/<string:subject_type>/<string:subject_id>/grants")
class PortalAccessSubjectGrants(Resource):
    """Every grant naming one person or organization, on the resources the caller manages."""

    @setup_required
    @login_required
    @account_initialization_required
    @with_session(write=False)
    @with_current_tenant_id
    def get(self, current_tenant_id: str, session: Session, subject_type: str, subject_id: str):
        identity, _ = _caller()
        if identity is None:
            return _NO_IDENTITY
        try:
            ((kind, sid),) = grants.parse_subjects([{"subject_type": subject_type, "subject_id": subject_id}])
        except grants.GrantError as exc:
            return {"code": exc.code, "message": exc.message}, exc.status
        account = current_account_with_tenant().account
        holdings = catalog.subject_holdings(session, current_tenant_id, account.id, identity, kind, sid)
        return {
            "data": [
                {
                    "kind": _KIND_OF[h.resource_type],
                    "resource_id": h.resource_id,
                    "resource_name": h.resource_name,
                    **h.grant.to_dict(),
                }
                for h in holdings
            ]
        }, 200


api.add_namespace(ns)

# The skill market rides on this blueprint for the reason its module docstring gives.
from .skill_market_api import market_ns  # noqa: E402

api.add_namespace(market_ns)

__all__ = ["api", "bp", "ns"]
