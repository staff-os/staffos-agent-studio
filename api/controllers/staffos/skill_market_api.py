"""Console endpoints for the skill market, under ``/console/api/staffos/portal-access/skill-market``.

On the portal-access blueprint rather than one of its own: the market acts as the signed-in person
toward SkillHub, with their gateway session, so it has nothing to stand on while portal-access is
off -- and a blueprint of its own would be one more name in ``extensions/ext_login.py`` and the
guard. Every request here has therefore already passed ``staffos.portal_access.guard``.

``/status`` answers whether the market is on; every other path is a 404 while it is off, which
the console reads the same way it reads portal-access's own 404. A local administrator has no
portal session and gets 403 ``no_portal_identity``, never 401 (see ``portal_access_api``).

Installing needs what importing a skill needs upstream (``skill.edit`` on the workspace, and an
editor role); updating needs publishing on the workspace and, on the skill itself, the edit and
publish keys portal-access grants hold (``staffos.portal_access.policy``). Thin on purpose: the rules
are in ``staffos.skill_market.service``.
"""

from __future__ import annotations

from flask import request
from flask_restx import Namespace, Resource
from pydantic import BaseModel, Field, ValidationError

from controllers.common.rbac import RBACCheck, Workspace
from controllers.console.flask_admission import console_account_admission
from controllers.console.wraps import (
    RBACPermission,
    account_initialization_required,
    edit_permission_required,
    setup_required,
)
from libs.login import current_account_with_tenant, login_required
from machinery.context import RequestContext
from staffos import skill_market
from staffos.portal_access import identity as identities
from staffos.skill_market.service import Caller, MarketError, SkillMarketService

market_ns = Namespace("staffos_skill_market", description="Skill market backed by SkillHub", path="/skill-market")

_OFF = ({"code": "skill_market_disabled", "message": "The skill market is not enabled."}, 404)
_NO_IDENTITY = ({"code": "no_portal_identity", "message": "No verified portal session."}, 403)


class InstallPayload(BaseModel):
    namespace: str = Field(min_length=1, max_length=64)
    slug: str = Field(min_length=1, max_length=64)
    version: str | None = Field(default=None, max_length=64)


class UpdatePayload(BaseModel):
    version: str | None = Field(default=None, max_length=64)
    confirm_overwrite: bool = False


def _caller(tenant_id: str, account_id: str) -> Caller | None:
    identity = identities.current()
    credentials = identities.credentials_from(request)
    if identity is None or credentials is None:
        return None
    return Caller(tenant_id=tenant_id, account_id=account_id, identity=identity, credentials=credentials)


def _current_caller() -> Caller | None:
    account_with_tenant = current_account_with_tenant()
    return _caller(account_with_tenant.tenant_id, account_with_tenant.account.id)


def _error(exc: MarketError) -> tuple[dict[str, object], int]:
    return exc.to_dict(), exc.status


def _int_arg(name: str, default: int, *, low: int, high: int) -> int:
    try:
        return max(low, min(int(request.args.get(name, default)), high))
    except (TypeError, ValueError):
        return default


@market_ns.route("/status")
class SkillMarketStatus(Resource):
    def get(self):
        return {"enabled": skill_market.enabled()}, 200


@market_ns.route("/skills")
class SkillMarketSearch(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self):
        if not skill_market.enabled():
            return _OFF
        caller = _current_caller()
        if caller is None:
            return _NO_IDENTITY
        try:
            return SkillMarketService().search(
                caller,
                q=(request.args.get("q") or "").strip()[:128],
                namespace=(request.args.get("namespace") or "").strip()[:64] or None,
                page=_int_arg("page", 0, low=0, high=1000),
                size=_int_arg("size", 20, low=1, high=50),
            ), 200
        except MarketError as exc:
            return _error(exc)


@market_ns.route("/skills/<string:namespace>/<string:slug>")
class SkillMarketDetail(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self, namespace: str, slug: str):
        if not skill_market.enabled():
            return _OFF
        caller = _current_caller()
        if caller is None:
            return _NO_IDENTITY
        try:
            return SkillMarketService().detail(caller, namespace[:64], slug[:64]), 200
        except MarketError as exc:
            return _error(exc)


@market_ns.route("/installs")
class SkillMarketInstalls(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def get(self):
        if not skill_market.enabled():
            return _OFF
        caller = _current_caller()
        if caller is None:
            return _NO_IDENTITY
        return {"data": SkillMarketService().installs(caller)}, 200

    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.SKILL_EDIT, Workspace())])
    @edit_permission_required
    def post(self, request_context: RequestContext):
        if not skill_market.enabled():
            return _OFF
        caller = _caller(request_context.active_workspace_id, request_context.account_id)
        if caller is None:
            return _NO_IDENTITY
        try:
            payload = InstallPayload.model_validate(request.get_json(silent=True) or {})
        except ValidationError as exc:
            return {"code": "invalid_request", "message": str(exc)}, 400
        try:
            result = SkillMarketService().install(
                caller, namespace=payload.namespace, slug=payload.slug, version=payload.version
            )
        except MarketError as exc:
            return _error(exc)
        return result, 201


@market_ns.route("/check-updates")
class SkillMarketCheckUpdates(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    def post(self):
        if not skill_market.enabled():
            return _OFF
        caller = _current_caller()
        if caller is None:
            return _NO_IDENTITY
        try:
            return {"data": SkillMarketService().check_updates(caller)}, 200
        except MarketError as exc:
            return _error(exc)


@market_ns.route("/installs/<uuid:skill_id>/update")
class SkillMarketUpdate(Resource):
    @console_account_admission(rbac_checks=[RBACCheck(RBACPermission.SKILL_PUBLISH, Workspace())])
    @edit_permission_required
    def post(self, request_context: RequestContext, skill_id):
        if not skill_market.enabled():
            return _OFF
        caller = _caller(request_context.active_workspace_id, request_context.account_id)
        if caller is None:
            return _NO_IDENTITY
        try:
            payload = UpdatePayload.model_validate(request.get_json(silent=True) or {})
        except ValidationError as exc:
            return {"code": "invalid_request", "message": str(exc)}, 400
        try:
            return SkillMarketService().update(
                caller, str(skill_id), version=payload.version, confirm_overwrite=payload.confirm_overwrite
            ), 200
        except MarketError as exc:
            return _error(exc)


__all__ = ["market_ns"]
