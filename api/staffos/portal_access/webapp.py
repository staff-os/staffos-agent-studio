"""Who may open an App's published web app.

Upstream serves a published web app to anyone holding its link. Dify Enterprise puts an access
service of its own in front (``SystemFeatureService.is_webapp_auth_enabled``); outside that edition
the passport endpoint hands every visitor an anonymous passport and nothing after it asks who they
are. With portal-access on, the portal already knows: the browser carries the gateway ``STAFFOS_SID``
cookie on the web app's requests just as on the console's.

**The rule.** Each App is in one of three modes (``models.WebAppAccessMode``), chosen by the people
who manage its access in the console:

* ``public`` -- anyone with the link, upstream's behaviour. Not offered, and read as
  ``organization``, while ``WEBAPP_PUBLIC_ACCESS_ENABLED`` (upstream's own setting) is off;
* ``organization`` -- anyone the portal vouches for. The mode of an App nobody has set;
* ``specific`` -- the people and organizations listed, and everyone who already reaches the App in
  the console: its owners, the people granted it (or its agent) at any level, the workspace
  administrators. The list is kept in the grants table under ``WEBAPP_RESOURCE_TYPE``.

**Where.** ``before_request`` on upstream's ``web`` blueprint, on every route but the few a page
needs before it knows who is asking (``OPEN_RULES``). No upstream file changes for it: the error
codes are the ones Dify Enterprise answers with, so the web app already sends the person to its
sign-in page (``web_sso_auth_required``) or shows why they were turned away
(``web_app_access_denied``).

**Which App.** A request can name its App twice: the ``X-App-Code`` header, and the passport it
carries. Upstream's routes believe the passport (``decode_jwt_token``), the passport endpoint the
header; so both are looked at, and the request has to be allowed on every App it names. Passports
issued before the gate was switched on never expire, so letting the passport alone decide would let
them in for good.

**Every request, not once.** The passport says nothing about the person, so it is not what lets
them in: every request is held to the live portal session -- one Redis read while the cached
identity lasts (see ``identity``). Signing out of the portal closes the web app within that TTL.

**Not covered.** The service API (``/v1``), MCP servers, Explore and installed apps (inside the
console, behind its own sign-in), human-input forms (their own single-use token) and signed file
links. A web app embedded in another site needs ``public``: the portal cookie does not reach a
third-party frame.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import sqlalchemy as sa
from flask import Response, request
from sqlalchemy.orm import Session
from werkzeug.exceptions import Unauthorized

from configs import dify_config
from constants import HEADER_NAME_APP_CODE
from core.db.session_factory import get_session_maker
from libs.datetime_utils import naive_utc_now
from libs.passport import PassportService
from libs.token import extract_webapp_passport
from models.account import AccountIntegrate
from models.agent import Agent
from models.model import App, Site
from staffos.audit import recorder as audit
from staffos.audit.models import AuditEvent
from staffos.invocations import portal_users
from staffos.platform.gateway import StaffOSGatewayClient

from . import enabled as portal_access_enabled
from . import identity as identities
from . import provider
from .directory import resolve_new_subjects
from .gateway import GatewayRejectedError, GatewayUnavailableError
from .grants import GrantError, Resource, SubjectGrant, load_resource, parse
from .grants import version as list_version
from .identity import GatewayCredentials, VerifiedIdentity
from .models import (
    DEFAULT_WEBAPP_ACCESS_MODE,
    WEBAPP_RESOURCE_TYPE,
    WEBAPP_USE_LEVEL,
    ResourceGrant,
    ResourceGrantAudit,
    ResourceType,
    WebAppAccessMode,
    WebAppAccessSetting,
)
from .policy import app_bindings, can_manage, granted_levels, is_workspace_admin, owned_ids, subject_clause

logger = logging.getLogger(__name__)

WEB_BLUEPRINT = "web"
# Routes a web app calls before it knows who is asking, or that answer for themselves without an
# App: the access mode and permission probes, system features, upstream's own web sign-in (an
# Enterprise feature, off here), and human-input forms, which carry a single-use token of their own.
OPEN_RULES = frozenset(
    {
        "/api/system-features",
        "/api/webapp/access-mode",
        "/api/webapp/permission",
        "/api/login",
        "/api/logout",
        "/api/email-code-login",
        "/api/email-code-login/validity",
        "/api/forgot-password",
        "/api/forgot-password/validity",
        "/api/forgot-password/resets",
        "/api/form/human_input/<string:form_token>",
        "/api/form/human_input/<string:form_token>/upload-token",
        "/api/human-input-forms/files",
    }
)
# Answered "signed out" rather than refused; see ``before_request``.
LOGIN_STATUS_RULE = "/api/login/status"

client = StaffOSGatewayClient()


def enforced() -> bool:
    """Whether web apps are held to the portal on this deployment."""
    return bool(portal_access_enabled() and dify_config.STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED)


def public_allowed() -> bool:
    return bool(dify_config.WEBAPP_PUBLIC_ACCESS_ENABLED)


def effective_mode(raw: str | None) -> WebAppAccessMode:
    """The mode an App is held to, from what is stored for it (``None``: nothing is)."""
    if raw is None:
        return DEFAULT_WEBAPP_ACCESS_MODE
    try:
        mode = WebAppAccessMode(raw)
    except ValueError:
        # Not something this code wrote. Closed, not open.
        return WebAppAccessMode.SPECIFIC
    if mode is WebAppAccessMode.PUBLIC and not public_allowed():
        return WebAppAccessMode.ORGANIZATION
    return mode


# -- the gate -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    app_id: str
    tenant_id: str
    mode: WebAppAccessMode


def _named_apps(session: Session, codes: list[str], end_user_ids: set[str] | None = None) -> set[str]:
    """Every App the request names: by code, and by the passport it carries for any of them.

    The end users those passports were issued to go into ``end_user_ids``, for the invocation log.
    """
    app_ids: set[str] = set()
    for code in codes:
        app_id = session.scalar(sa.select(Site.app_id).where(Site.code == code).limit(1))
        if app_id:
            app_ids.add(str(app_id))
    for code in codes or [""]:
        token = extract_webapp_passport(code, request)
        if not token:
            continue
        try:
            claims = PassportService().verify(token)
        except Unauthorized:
            # The route refuses it on its own.
            continue
        if claims.get("app_id"):
            app_ids.add(str(claims["app_id"]))
        if end_user_ids is not None and claims.get("end_user_id"):
            end_user_ids.add(str(claims["end_user_id"]))
    return app_ids


def _targets(session: Session, app_ids: Iterable[str]) -> list[_Target]:
    ids = sorted(set(app_ids))
    if not ids:
        return []
    rows = session.execute(
        sa.select(App.id, App.tenant_id, WebAppAccessSetting.access_mode)
        .outerjoin(
            WebAppAccessSetting,
            sa.and_(WebAppAccessSetting.tenant_id == App.tenant_id, WebAppAccessSetting.app_id == App.id),
        )
        .where(App.id.in_(ids))
    )
    # An id with no App is left to the route, which answers 404.
    return [_Target(str(app_id), str(tenant_id), effective_mode(raw)) for app_id, tenant_id, raw in rows]


def may_use(session: Session, tenant_id: str, app_id: str, identity: VerifiedIdentity) -> bool:
    """For an App in ``specific`` mode: whether this person is on its list or already reaches it."""
    listed = session.scalar(
        sa.select(ResourceGrant.id)
        .where(
            ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
            ResourceGrant.tenant_id == tenant_id,
            ResourceGrant.resource_type == WEBAPP_RESOURCE_TYPE,
            ResourceGrant.resource_id == app_id,
            sa.or_(ResourceGrant.expires_at.is_(None), ResourceGrant.expires_at > naive_utc_now()),
            subject_clause(identity),
        )
        .limit(1)
    )
    if listed is not None:
        return True
    roster, _ = app_bindings(session, tenant_id, [app_id])
    agent_id = roster.get(app_id)
    if granted_levels(session, tenant_id, ResourceType.APP, identity, [app_id]):
        return True
    if agent_id and granted_levels(session, tenant_id, ResourceType.AGENT, identity, [agent_id]):
        return True
    account_id = session.scalar(
        sa.select(AccountIntegrate.account_id)
        .where(AccountIntegrate.provider == provider(), AccountIntegrate.open_id == identity.external_user_id)
        .limit(1)
    )
    if account_id is None:
        # Never signed in to the console: neither an owner nor an administrator.
        return False
    account_id = str(account_id)
    if is_workspace_admin(session, tenant_id, account_id):
        return True
    if owned_ids(session, tenant_id, ResourceType.APP, account_id, [app_id]):
        return True
    return agent_id is not None and bool(owned_ids(session, tenant_id, ResourceType.AGENT, account_id, [agent_id]))


def _json(status: int, body: dict[str, object]) -> Response:
    return Response(json.dumps(body, ensure_ascii=False), status=status, content_type="application/json")


def _chinese() -> bool:
    tag = request.cookies.get("locale") or request.accept_languages.best or ""
    return tag.strip().lower().startswith("zh")


def _sign_in_required(reason: str) -> Response:
    logger.info("web app needs a portal session: %s", reason)
    # The web app does not show this text; it goes to its sign-in page.
    return _json(401, {"code": "web_sso_auth_required", "message": "Sign in to the portal first.", "status": 401})


def _denied() -> Response:
    message = (
        "你没有使用此应用的权限，请联系应用负责人开通。"
        if _chinese()
        else "You do not have access to this app. Ask its owner to add you."
    )
    return _json(401, {"code": "web_app_access_denied", "message": message, "status": 401})


def _gateway_unavailable() -> Response:
    message = "The StaffOS Platform gateway is not reachable. Please try again later."
    return _json(503, {"code": "portal_access_unavailable", "message": message, "status": 503})


def judge(codes: Iterable[str]) -> Response | None:
    """``None`` when the request may go on to every App it names; otherwise the refusal."""
    named = [code for code in codes if code]
    end_user_ids: set[str] = set()
    with get_session_maker()() as session:
        closed = [
            t
            for t in _targets(session, _named_apps(session, named, end_user_ids))
            if t.mode is not WebAppAccessMode.PUBLIC
        ]
    if not closed:
        return None

    candidates = identities.candidates_from(request)
    if not candidates:
        return _sign_in_required("no gateway session on the request")
    try:
        credentials, identity, _ = identities.resolve_any(candidates, client, None)
    except GatewayRejectedError as exc:
        return _sign_in_required(f"gateway rejected the session ({exc})")
    except GatewayUnavailableError:
        return _gateway_unavailable()

    specific = [t for t in closed if t.mode is WebAppAccessMode.SPECIFIC]
    if specific:
        with get_session_maker()() as session:
            for target in specific:
                if not may_use(session, target.tenant_id, target.app_id, identity):
                    logger.info("gateway user %s is not on web app %s", identity.external_user_id, target.app_id)
                    audit.note(
                        AuditEvent.WEBAPP_DENIED,
                        tenant_id=target.tenant_id,
                        external_id=identity.external_user_id,
                        external_name=identity.display_name,
                        resource_type="app",
                        resource_id=target.app_id,
                    )
                    return _denied()
    identities.remember_for_request(identity, credentials)
    if end_user_ids and dify_config.STAFFOS_INVOCATION_LOG_ENABLED:
        # Let in under these passports: the invocation log can name the person behind their runs.
        portal_users.remember(
            end_user_ids, external_user_id=identity.external_user_id, display_name=identity.display_name
        )
    return None


def before_request() -> Response | None:
    if request.blueprint != WEB_BLUEPRINT or request.method == "OPTIONS":
        return None
    rule = request.url_rule.rule if request.url_rule is not None else None
    if rule is None or rule in OPEN_RULES:
        return None
    codes = [(request.headers.get(HEADER_NAME_APP_CODE) or "").strip()]
    if rule == LOGIN_STATUS_RULE:
        codes.append((request.args.get("app_code") or "").strip())
    refusal = judge(codes)
    if refusal is not None and rule == LOGIN_STATUS_RULE:
        # The web app asks this first, on its own pages and on its sign-in page alike, and treats
        # an error here as fatal (it stays on its spinner). Upstream would answer "signed in" off
        # an old passport, and the sign-in page would send the person straight back to an App that
        # turns them away again. "Signed out" makes the App's next call get the real answer.
        return _json(200, {"logged_in": False, "app_logged_in": False})
    return refusal


# -- managing it in the console -------------------------------------------------------------


@dataclass(frozen=True)
class Managed:
    """The App or roster Agent whose access the console manages, and the App behind its web app."""

    resource: Resource
    app_id: str


def load(session: Session, tenant_id: str, resource_type: ResourceType, resource_id: str) -> Managed | None:
    if resource_type not in (ResourceType.APP, ResourceType.AGENT):
        return None
    resource = load_resource(session, tenant_id, resource_type, resource_id)
    if resource is None:
        return None
    if resource_type is ResourceType.APP:
        return Managed(resource, resource.id)
    app_id = session.scalar(sa.select(Agent.app_id).where(Agent.id == resource.id).limit(1))
    return Managed(resource, str(app_id)) if app_id else None


def _require_manager(session: Session, managed: Managed, account_id: str, identity: VerifiedIdentity) -> None:
    resource = managed.resource
    if not can_manage(session, resource.tenant_id, account_id, identity, resource.resource_type, resource.id):
        raise GrantError(403, "forbidden", "only the owners and the workspace administrators manage access")


def _stored_mode(session: Session, managed: Managed) -> WebAppAccessMode:
    raw = session.scalar(
        sa.select(WebAppAccessSetting.access_mode)
        .where(
            WebAppAccessSetting.tenant_id == managed.resource.tenant_id,
            WebAppAccessSetting.app_id == managed.app_id,
        )
        .limit(1)
    )
    return effective_mode(raw)


def _subjects(session: Session, managed: Managed) -> list[SubjectGrant]:
    rows = session.scalars(
        sa.select(ResourceGrant).where(
            ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
            ResourceGrant.tenant_id == managed.resource.tenant_id,
            ResourceGrant.resource_type == WEBAPP_RESOURCE_TYPE,
            ResourceGrant.resource_id == managed.app_id,
        )
    ).all()
    return sorted(
        (
            SubjectGrant(
                subject_type=row.subject_type,
                subject_id=row.subject_id,
                subject_name=row.subject_name,
                include_descendants=row.include_descendants,
                expires_at=row.expires_at,
                level=row.level,
            )
            for row in rows
        ),
        key=lambda g: g.subject,
    )


def _version(mode: WebAppAccessMode, subjects: list[SubjectGrant]) -> str:
    return hashlib.sha256(f"{mode.value}\0{list_version(subjects)}".encode()).hexdigest()[:32]


def _serialise(mode: WebAppAccessMode, subjects: list[SubjectGrant]) -> dict[str, object]:
    return {
        "access_mode": mode.value,
        "subjects": [s.to_dict() for s in subjects],
        "version": _version(mode, subjects),
        "modes": [m.value for m in WebAppAccessMode if m is not WebAppAccessMode.PUBLIC or public_allowed()],
        "enforced": enforced(),
    }


def view(session: Session, managed: Managed, *, account_id: str, identity: VerifiedIdentity) -> dict[str, object]:
    _require_manager(session, managed, account_id, identity)
    return _serialise(_stored_mode(session, managed), _subjects(session, managed))


def _parse_mode(value: object) -> WebAppAccessMode:
    try:
        mode = WebAppAccessMode(str(value))
    except ValueError:
        raise GrantError(400, "invalid_access_mode", "access_mode must be public, organization or specific") from None
    if mode is WebAppAccessMode.PUBLIC and not public_allowed():
        raise GrantError(400, "public_access_disabled", "this deployment does not allow public web apps")
    return mode


def _parse_subjects(payload: object) -> list[SubjectGrant]:
    if not isinstance(payload, list):
        raise GrantError(400, "invalid_grants", "subjects must be a list")
    # Every entry is at the one level this list has; the console need not send it.
    items = [{**item, "level": WEBAPP_USE_LEVEL} if isinstance(item, dict) else item for item in payload]
    return parse(items, levels=(WEBAPP_USE_LEVEL,))


def replace(
    session: Session,
    managed: Managed,
    *,
    account_id: str,
    identity: VerifiedIdentity,
    credentials: GatewayCredentials,
    client: StaffOSGatewayClient,
    payload: dict[str, object],
) -> dict[str, object]:
    """Save the mode and the list as a whole, as ``grants.replace`` saves a resource's grants."""
    _require_manager(session, managed, account_id, identity)
    tenant_id = managed.resource.tenant_id

    session.execute(sa.select(App.id).where(App.id == managed.app_id).with_for_update())
    before_mode = _stored_mode(session, managed)
    before = _subjects(session, managed)
    expected = payload.get("version")
    if not isinstance(expected, str) or expected != _version(before_mode, before):
        raise GrantError(412, "grants_changed", "the access changed since it was loaded; reload and try again")

    mode = _parse_mode(payload.get("access_mode"))
    wanted = _parse_subjects(payload.get("subjects"))
    previous_expiry = {g.subject: g.expires_at for g in before}
    now = naive_utc_now()
    for g in wanted:
        changed = g.subject not in previous_expiry or previous_expiry[g.subject] != g.expires_at
        if changed and g.expires_at is not None and g.expires_at <= now:
            raise GrantError(400, "invalid_grants", "expires_at must be in the future")

    known = {g.subject: g.subject_name for g in before}
    new_subjects = [g.subject for g in wanted if g.subject not in known]
    if new_subjects:
        found = resolve_new_subjects(client, credentials, identity, new_subjects)
        if any(subject not in found for subject in new_subjects):
            raise GrantError(403, "subject_out_of_scope", "some people or organizations are outside what you can see")
        known.update({subject: found[subject].name for subject in new_subjects})
    after = sorted(
        (
            SubjectGrant(
                subject_type=g.subject_type,
                subject_id=g.subject_id,
                subject_name=known[g.subject],
                include_descendants=g.include_descendants,
                expires_at=g.expires_at,
                level=WEBAPP_USE_LEVEL,
            )
            for g in wanted
        ),
        key=lambda g: g.subject,
    )

    setting = session.scalar(
        sa.select(WebAppAccessSetting)
        .where(WebAppAccessSetting.tenant_id == tenant_id, WebAppAccessSetting.app_id == managed.app_id)
        .limit(1)
    )
    if setting is None:
        session.add(
            WebAppAccessSetting(
                tenant_id=tenant_id, app_id=managed.app_id, access_mode=mode.value, updated_by=account_id
            )
        )
    else:
        setting.access_mode = mode.value
        setting.updated_by = account_id

    session.execute(
        sa.delete(ResourceGrant).where(
            ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
            ResourceGrant.tenant_id == tenant_id,
            ResourceGrant.resource_type == WEBAPP_RESOURCE_TYPE,
            ResourceGrant.resource_id == managed.app_id,
        )
    )
    for g in after:
        session.add(
            ResourceGrant(
                tenant_id=tenant_id,
                resource_type=WEBAPP_RESOURCE_TYPE,
                resource_id=managed.app_id,
                subject_type=g.subject_type,
                subject_id=g.subject_id,
                subject_name=g.subject_name[:255],
                include_descendants=g.include_descendants,
                level=WEBAPP_USE_LEVEL,
                expires_at=g.expires_at,
                created_by=account_id,
            )
        )
    session.add(
        ResourceGrantAudit(
            tenant_id=tenant_id,
            resource_type=WEBAPP_RESOURCE_TYPE,
            resource_id=managed.app_id,
            actor_account_id=account_id,
            actor_external_id=identity.external_user_id,
            event="webapp_access.replaced",
            detail=json.dumps(
                {
                    "before": {"access_mode": before_mode.value, "subjects": [g.to_dict() for g in before]},
                    "after": {"access_mode": mode.value, "subjects": [g.to_dict() for g in after]},
                },
                ensure_ascii=False,
            ),
        )
    )
    session.commit()
    return _serialise(mode, after)
