"""The per-request check: a signed-in console request must still hold its gateway session, and
an agent action must be one the person holds on that agent.

Runs before every request on the console blueprints, ahead of the route's own decorators.

**Identity.** A request that carries a console account must also carry the browser's gateway
``STAFFOS_SID`` cookie, the gateway must still vouch for it (``identity.resolve``, cached 60s), and the
account must be the one linked to that gateway user. A browser may send several ``STAFFOS_SID`` cookies;
the one that passes all of this is the one the request acts as (``identity.resolve_any``). Anything
else ends the console session: 401 with the cookies cleared, so the frontend cannot refresh its way
back in and lands on the sign-in page, which sends the person to the portal. A gateway that cannot
be asked is 503, never a pass. Requests without an account -- the sign-in bridge, system features,
token refresh -- are none of this module's business; their routes decide for themselves. So are
local administrators -- workspace owners and admins no gateway user is linked to (``local_admin``):
they pass without a gateway session and are left to upstream's role checks.

**Resource actions.** Upstream already annotates its app and agent routes with the scene they
need (``rbac_checks`` on the view, left there by ``rbac_permission_required`` and
``console_account_admission``) and enforces them itself only while RBAC_ENABLED is on. This
module reads the same annotations, so there is no route list here to fall behind upstream:

* one decorator's checks are alternatives -- typically an App scene and an Agent scene on a route
  shared by both kinds of App, of which exactly one locates;
* stacked decorators are all required;
* only app and agent scenes are judged here. A route, or a decorator, whose checks locate neither
  is left to the role checks upstream applies without RBAC.

A scene this module does not recognise maps to a key nothing grants, so a new upstream scene is
refused until it is mapped, not waved through. An app route that carries no app scene at all
still needs the person to see the App, as ``get_app_model`` -- and with it ``app.visible`` --
already demands of nearly every one of them.

**Skills** carry only workspace-wide scenes upstream, so they are judged by the ``skill_id`` in the
path instead (``enforce_skill``): reading needs ``view``, changing needs ``edit``, and the scene on
the route, where there is one, names the exact key.

**Knowledge bases** are annotated upstream, but not always with what the route does to them --
deleting one is filed under "edit" -- and the RAG pipeline's draft routes carry no scene at all.
So they get a check of their own too (``enforce_dataset``): the knowledge base is found through
the route's own locators, or through ``dataset_id`` / ``pipeline_id`` in the path; the scene names
the key, a short table corrects the scenes that understate the action, and an unannotated route
needs ``view`` to read and ``edit`` to change.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from flask import Response, current_app, request
from werkzeug.exceptions import HTTPException

from controllers.common.rbac import RBAC_CHECKS_ATTR, RBACCheck
from core.db.session_factory import get_session_maker
from core.rbac import RBACPermission, RBACResourceScope
from libs.login import current_account_with_tenant_optional
from libs.token import build_force_logout_cookie_headers
from models.agent import Agent, AgentScope
from models.dataset import Dataset
from models.model import App
from models.skill import Skill
from staffos.platform.gateway import StaffOSGatewayClient

from . import identity as identities
from . import local_admin
from .gateway import GatewayRejectedError, GatewayUnavailableError
from .identity import VerifiedIdentity
from .models import ResourceType
from .policy import (
    APP_PREVIEW_KEY,
    CREATE_KEY,
    DATASET_API_KEY_MANAGE_KEY,
    DATASET_DELETE_KEY,
    DATASET_EDIT_KEY,
    DATASET_KEYS,
    DATASET_READONLY_KEY,
    SKILL_DELETE_KEY,
    SKILL_EDIT_KEY,
    SKILL_PUBLISH_KEY,
    SKILL_VIEW_KEY,
    allowed,
    app_bindings,
    can_create,
    keys_on,
)
from .provisioning import linked_open_id, sync_account_role

logger = logging.getLogger(__name__)

# Blueprints whose requests carry a console account. Scenes are only read on "console": the
# enterprise blueprints are this codebase's own and check their own permissions.
GUARDED_BLUEPRINTS = frozenset({"console", "staffos_console", "staffos_portal_access"})
SCENE_BLUEPRINT = "console"

_MAX_WRAPPER_DEPTH = 64

client = StaffOSGatewayClient()


def scene_key(scene: RBACPermission) -> str | None:
    """The permission key an agent scene stands for; ``None`` for scenes that are not agents'."""
    if scene is RBACPermission.AGENT_CREATE:
        return CREATE_KEY
    if scene.scope is RBACResourceScope.AGENT and scene.value.startswith("agent_"):
        return "agent.acl." + scene.value.removeprefix("agent_")
    return None


def scene_target(scene: RBACPermission) -> tuple[ResourceType, str] | None:
    """The resource type and permission key a scene stands for; ``None`` for scenes not judged here.

    Workspace-wide app scenes (creating apps) stay with upstream's role checks.
    """
    key = scene_key(scene)
    if key is not None:
        return ResourceType.AGENT, key
    if scene.value.startswith("app_") and scene.scope is RBACResourceScope.APP:
        return ResourceType.APP, "app.acl." + scene.value.removeprefix("app_")
    return None


_SKILL_SCENE_KEYS: dict[RBACPermission, str] = {
    RBACPermission.SKILL_VIEW: SKILL_VIEW_KEY,
    RBACPermission.SKILL_EDIT: SKILL_EDIT_KEY,
    RBACPermission.SKILL_PUBLISH: SKILL_PUBLISH_KEY,
    RBACPermission.SKILL_DELETE: SKILL_DELETE_KEY,
}
# Routes whose scene describes the workspace-wide half of the action rather than what is done to
# the skill in the path: duplicating needs the right to create a skill, and only to see the source.
_SKILL_READ_ONLY_VIEWS = frozenset({"controllers.console.workspace.skills.WorkspaceSkillDuplicateApi"})


def rbac_check_groups(view: Callable[..., Any]) -> list[tuple[RBACCheck, ...]]:
    """Each RBAC decorator's checks on a view, outermost first.

    ``functools.wraps`` copies a function's ``__dict__`` outwards, so the same tuple can be seen
    on several wrappers; it is one decorator, counted once.
    """
    groups: list[tuple[RBACCheck, ...]] = []
    seen: set[int] = set()
    func: Any = view
    for _ in range(_MAX_WRAPPER_DEPTH):
        if func is None:
            break
        checks = getattr(func, "__dict__", {}).get(RBAC_CHECKS_ATTR)
        if checks and id(checks) not in seen:
            seen.add(id(checks))
            groups.append(tuple(checks))
        func = getattr(func, "__wrapped__", None)
    return groups


def _view_method() -> Callable[..., Any] | None:
    view = current_app.view_functions.get(request.endpoint or "")
    view_class = getattr(view, "view_class", None)
    if view_class is None:
        return view
    method = "get" if request.method == "HEAD" else request.method.lower()
    return getattr(view_class, method, None)


def _view_class_name() -> str | None:
    view = current_app.view_functions.get(request.endpoint or "")
    view_class = getattr(view, "view_class", None)
    return f"{view_class.__module__}.{view_class.__qualname__}" if view_class is not None else None


_LOGOUT_VIEW = "controllers.console.auth.login.LogoutApi"


# -- responses ------------------------------------------------------------------------------


def _json(status: int, code: str, message: str, headers: Sequence[tuple[str, str]] = ()) -> Response:
    return Response(
        json.dumps({"code": code, "message": message, "status": status}),
        status=status,
        content_type="application/json",
        headers=list(headers),
    )


def _signed_out(reason: str) -> Response:
    logger.info("ending console session: %s", reason)
    cookies = [("Set-Cookie", value) for value in build_force_logout_cookie_headers()]
    return _json(401, "unauthorized", "The portal session has ended. Please sign in again.", cookies)


def _gateway_unavailable() -> Response:
    return _json(503, "portal_access_unavailable", "The StaffOS Platform gateway is not reachable. Please try again later.")


def _forbidden() -> Response:
    return _json(403, "forbidden", "You do not have permission to perform this action on this resource.")


# -- the hook -------------------------------------------------------------------------------


def before_request() -> Response | None:
    if request.blueprint not in GUARDED_BLUEPRINTS or request.method == "OPTIONS":
        return None
    account, tenant_id = current_account_with_tenant_optional()
    if account is None:
        return None
    with get_session_maker()() as session:
        open_id = linked_open_id(session, account.id)
        if open_id is None and local_admin.is_local_admin(session, account.id):
            # A local administrator: no portal identity to hold it to, so none is remembered --
            # the filters then leave every list as upstream's role checks have it -- and signing
            # out leaves the portal alone.
            return None

    candidates = identities.candidates_from(request)
    if _view_class_name() == _LOGOUT_VIEW:
        _sign_out_of_gateway(candidates)
        return None
    if not candidates:
        return _signed_out("no gateway session on the request")
    try:
        credentials, identity, fresh = identities.resolve_any(candidates, client, open_id)
    except GatewayRejectedError as exc:
        return _signed_out(f"gateway rejected the session ({exc})")
    except GatewayUnavailableError:
        return _gateway_unavailable()

    if open_id != identity.external_user_id:
        return _signed_out(f"account {account.id} is not linked to the gateway user")
    if fresh:
        # Roles follow portal-access functions; doing it on fresh verification only keeps the write
        # off the hot path while bounding the lag by the cache TTL.
        sync_account_role(account.id, identity)

    identities.remember_for_request(identity, credentials)
    if request.blueprint == SCENE_BLUEPRINT and tenant_id:
        return (
            enforce_scenes(tenant_id, account.id, identity)
            or enforce_skill(tenant_id, account.id, identity)
            or enforce_dataset(tenant_id, account.id, identity)
        )
    return None


def _sign_out_of_gateway(candidates: Sequence[identities.GatewayCredentials]) -> None:
    """Signing out here signs out of the portal too; the console's own logout then proceeds.

    Every session the browser sent is signed out: which one is live is not worth a lookup here,
    and the dead ones are refused harmlessly.
    """
    for credentials in candidates:
        identities.forget(credentials)
        try:
            client.logout(credentials.session_id, credentials.user_agent)
        except (GatewayRejectedError, GatewayUnavailableError):
            # Already gone, or unreachable: the console session ends either way.
            logger.info("gateway logout did not complete")


# -- scenes ---------------------------------------------------------------------------------


def enforce_scenes(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> Response | None:
    view = _view_method()
    if view is None:
        return None
    path_args: Mapping[str, object] = request.view_args or {}
    located_any = False
    for group in rbac_check_groups(view):
        verdict = _group_verdict(group, tenant_id, account_id, identity, path_args)
        if verdict is False:
            return _forbidden()
        located_any = located_any or verdict is True
    if not located_any and _app_hidden(tenant_id, account_id, identity, path_args):
        return _forbidden()
    return None


def _group_verdict(
    group: Sequence[RBACCheck],
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    path_args: Mapping[str, object],
) -> bool | None:
    """True/False for a decorator whose checks locate an app or agent; None when none of them do."""
    located: list[tuple[ResourceType, str, RBACResourceScope, str]] = []
    for check in group:
        target = scene_target(check.scene)
        if target is None:
            continue
        try:
            resource = check.locator.locate(tenant_id, path_args)
        except (ValueError, HTTPException):
            continue
        if resource is not None:
            located.append((*target, resource.scope, resource.id))
    if not located:
        return None

    with get_session_maker()() as session:
        for resource_type, key, scope, resource_id in located:
            if scope is RBACResourceScope.WORKSPACE:
                if key == CREATE_KEY and can_create(identity):
                    return True
                continue
            if resource_type is ResourceType.APP:
                exists = session.scalar(
                    sa.select(App.id).where(App.tenant_id == tenant_id, App.id == resource_id).limit(1)
                )
                if exists is None:
                    # The route answers 404 itself.
                    return None
                if key in keys_on(session, tenant_id, account_id, identity, ResourceType.APP, resource_id):
                    return True
                continue
            agent = session.scalar(
                sa.select(Agent).where(Agent.tenant_id == tenant_id, Agent.id == resource_id).limit(1)
            )
            if agent is None or agent.scope != AgentScope.ROSTER:
                # Missing: the route answers 404 itself. Workflow-local: governed by its workflow
                # App, as upstream's own AgentBehindApp locator also decides.
                return None
            if allowed(session, agent, account_id, identity, key):
                return True
    return False


def _app_hidden(tenant_id: str, account_id: str, identity: VerifiedIdentity, path_args: Mapping[str, object]) -> bool:
    """An app route with no app scene: refused only when the person may not even see the App.

    Agent Apps and workflow-only runtime Apps are not judged as Apps (see ``policy``).
    """
    raw_app_id = path_args.get("app_id")
    if not raw_app_id:
        return False
    app_id = str(raw_app_id)
    with get_session_maker()() as session:
        exists = session.scalar(sa.select(App.id).where(App.tenant_id == tenant_id, App.id == app_id).limit(1))
        if exists is None:
            return False
        roster, backing = app_bindings(session, tenant_id, [app_id])
        if roster or backing:
            return False
        return APP_PREVIEW_KEY not in keys_on(session, tenant_id, account_id, identity, ResourceType.APP, app_id)


# -- skills ---------------------------------------------------------------------------------


def skill_key_for_request(view: Callable[..., Any] | None) -> str:
    """Which skill key this request needs on the skill named in its path."""
    if _view_class_name() in _SKILL_READ_ONLY_VIEWS:
        return SKILL_VIEW_KEY
    if view is not None:
        for group in rbac_check_groups(view):
            for check in group:
                if check.scene in _SKILL_SCENE_KEYS:
                    return _SKILL_SCENE_KEYS[check.scene]
    return SKILL_VIEW_KEY if request.method in ("GET", "HEAD") else SKILL_EDIT_KEY


def enforce_skill(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> Response | None:
    raw_skill_id = (request.view_args or {}).get("skill_id")
    if not raw_skill_id:
        return None
    skill_id = str(raw_skill_id)
    key = skill_key_for_request(_view_method())
    with get_session_maker()() as session:
        exists = session.scalar(sa.select(Skill.id).where(Skill.tenant_id == tenant_id, Skill.id == skill_id).limit(1))
        if exists is None:
            # The route answers 404 itself.
            return None
        if key in keys_on(session, tenant_id, account_id, identity, ResourceType.SKILL, skill_id):
            return None
    return _forbidden()


# -- knowledge bases ------------------------------------------------------------------------


_DATASET_SCENE_KEYS: dict[RBACPermission, str] = {
    scene: "dataset.acl." + scene.value.removeprefix("dataset_")
    for scene in RBACPermission
    if scene.value.startswith("dataset_") and "dataset.acl." + scene.value.removeprefix("dataset_") in DATASET_KEYS
}
_DATASET_SCENE_KEYS[RBACPermission.DATASET_API_KEY_MANAGE] = DATASET_API_KEY_MANAGE_KEY

# Routes whose scene understates what they do to the knowledge base in the path, by view class
# and method.
_DATASET_KEY_OVERRIDES: dict[tuple[str, str], str] = {
    # Upstream files deleting a knowledge base under "edit"; here it stays with the owners.
    ("controllers.console.datasets.datasets.DatasetApi", "DELETE"): DATASET_DELETE_KEY,
    # GETs that re-import from Notion, rewriting the documents.
    ("controllers.console.datasets.data_source.DataSourceNotionDatasetSyncApi", "GET"): DATASET_EDIT_KEY,
    ("controllers.console.datasets.data_source.DataSourceNotionDocumentSyncApi", "GET"): DATASET_EDIT_KEY,
}


def _dataset_by_pipeline(tenant_id: str, pipeline_id: str) -> str | None:
    with get_session_maker()() as session:
        dataset_id = session.scalar(
            sa.select(Dataset.id).where(Dataset.tenant_id == tenant_id, Dataset.pipeline_id == pipeline_id).limit(1)
        )
    return str(dataset_id) if dataset_id else None


def dataset_requirement(tenant_id: str, view: Callable[..., Any] | None) -> tuple[str, str] | None:
    """(knowledge base id, key this request needs on it), or None for a route about no knowledge base."""
    path_args: Mapping[str, object] = request.view_args or {}
    dataset_id: str | None = None
    key: str | None = None
    for group in rbac_check_groups(view) if view is not None else []:
        for check in group:
            if check.scene.scope is not RBACResourceScope.DATASET:
                continue
            try:
                located = check.locator.locate(tenant_id, path_args)
            except (ValueError, HTTPException):
                continue
            if located is None or located.scope is not RBACResourceScope.DATASET or not located.id:
                continue
            dataset_id = dataset_id or str(located.id)
            # A scene nothing maps to needs a key nothing grants: refused until it is mapped.
            key = key or _DATASET_SCENE_KEYS.get(check.scene, f"dataset.acl.unmapped.{check.scene.value}")
    if dataset_id is None:
        if path_args.get("dataset_id"):
            dataset_id = str(path_args["dataset_id"])
        elif path_args.get("pipeline_id"):
            dataset_id = _dataset_by_pipeline(tenant_id, str(path_args["pipeline_id"]))
    if dataset_id is None:
        return None
    method = "GET" if request.method == "HEAD" else request.method
    override = _DATASET_KEY_OVERRIDES.get((_view_class_name() or "", method))
    if override is not None:
        key = override
    if key is None:
        key = DATASET_READONLY_KEY if method == "GET" else DATASET_EDIT_KEY
    return dataset_id, key


def enforce_dataset(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> Response | None:
    requirement = dataset_requirement(tenant_id, _view_method())
    if requirement is None:
        return None
    dataset_id, key = requirement
    with get_session_maker()() as session:
        exists = session.scalar(
            sa.select(Dataset.id).where(Dataset.tenant_id == tenant_id, Dataset.id == dataset_id).limit(1)
        )
        if exists is None:
            # The route answers 404 itself.
            return None
        if key in keys_on(session, tenant_id, account_id, identity, ResourceType.DATASET, dataset_id):
            return None
    return _forbidden()
