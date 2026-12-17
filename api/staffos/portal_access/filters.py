"""What a person is shown: app, agent, skill and knowledge base lists, lookups by id, and the
permission keys the console draws its buttons from.

All of it hangs off hook points upstream code already calls (``staffos.hooks``); importing this
module registers the handlers, and ``ext_staffos`` imports it only when portal-access is on. Each
handler re-checks the switch and needs the identity the guard verified for this request: with no
identity -- a background task, the service API, any path the guard does not cover -- the handlers
pass their input through, as data scoping does for the same paths.

The answers come from ``policy``; this module only translates them into each hook's shape:

``agent.list_stmt`` / ``app.list_filters`` / ``skill.list_stmt`` / ``dataset.list_stmt``
    Listed: what the person owns or was granted (either level). Agent Apps follow their agent.
    Workspace administrators see everything, agents still subject to the portal-access functions.
    For knowledge bases the handler replaces upstream's own visibility setting rather than
    narrowing it (see the hook's call site in ``DatasetService.get_datasets``).
``agent.visible`` / ``app.visible``
    Looked up by id: the same rule, as a miss rather than a refusal, so upstream answers with its
    own not-found error and does not confirm the resource exists. Skills looked up by id are the
    guard's (``guard.enforce_skill``), and so are knowledge bases (``guard.enforce_dataset``,
    with ``dataset.permission_check`` standing upstream's own per-dataset check down).
``rbac.my_permissions``
    The snapshot behind ``permission_keys`` in app and agent payloads. Without RBAC upstream hands
    every editor every key; here the defaults are emptied and each reachable resource gets exactly
    the keys the person holds on it, so the console shows only the actions that will succeed.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from models import Account
from models.account import TenantAccountRole
from models.agent import Agent, AgentScope
from staffos import hooks

from . import enabled
from . import identity as identities
from .identity import VerifiedIdentity
from .models import ResourceType
from .policy import (
    CREATE_KEY,
    PREVIEW_KEY,
    agent_keys_as_app_keys,
    app_bindings,
    app_keys,
    can_create,
    ceiling,
    effective_keys,
    function_keys,
    keys_on_agent,
    may_view_app,
    visible_agents_clause,
    visible_apps_clause,
    visible_datasets_clause,
    visible_skills_clause,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from models.model import App
    from services.rbac.contracts import MyPermissionsResponse, ResourcePermissionSnapshot

logger = logging.getLogger(__name__)


def _subject() -> tuple[Account, str, VerifiedIdentity] | None:
    """The signed-in account, its workspace and its verified identity -- or None to pass through."""
    if not enabled():
        return None
    identity = identities.current()
    if identity is None:
        return None
    from libs.login import current_account_with_tenant_optional

    account, tenant_id = current_account_with_tenant_optional()
    if account is None or tenant_id is None:
        return None
    return account, tenant_id, identity


def _is_admin(account: Account) -> bool:
    return bool(account.role) and TenantAccountRole.is_privileged_role(TenantAccountRole(account.role))


# -- lists ----------------------------------------------------------------------------------


@hooks.filter_("agent.list_stmt")
def _filter_agent_list(stmt: Any, **_: Any) -> Any:
    subject = _subject()
    if subject is None:
        return stmt
    account, tenant_id, identity = subject
    if _is_admin(account):
        return stmt if PREVIEW_KEY in function_keys(identity) else stmt.where(sa.false())
    return stmt.where(visible_agents_clause(tenant_id, account.id, identity))


@hooks.filter_("app.list_filters")
def _filter_app_list(filters: list[Any], **_: Any) -> list[Any]:
    subject = _subject()
    if subject is None:
        return filters
    account, tenant_id, identity = subject
    admin = _is_admin(account)
    if admin and PREVIEW_KEY in function_keys(identity):
        return filters
    return [*filters, visible_apps_clause(tenant_id, account.id, identity, admin=admin)]


@hooks.filter_("skill.list_stmt")
def _filter_skill_list(stmt: Any, **_: Any) -> Any:
    subject = _subject()
    if subject is None:
        return stmt
    account, tenant_id, identity = subject
    if _is_admin(account):
        return stmt
    return stmt.where(visible_skills_clause(tenant_id, account.id, identity))


@hooks.filter_("dataset.list_stmt")
def _filter_dataset_list(governed: Any, *, stmt: Any, **_: Any) -> Any:
    """The statement to list with instead of upstream's visibility rules -- or ``governed`` (None)
    when portal-access does not speak for this request, and upstream's rules apply."""
    subject = _subject()
    if subject is None:
        return governed
    account, tenant_id, identity = subject
    if _is_admin(account):
        return stmt
    return stmt.where(visible_datasets_clause(tenant_id, account.id, identity))


@hooks.filter_("dataset.permission_check")
def _skip_dataset_permission_check(check: bool, **_: Any) -> bool:
    """False when portal-access decides who reaches knowledge bases: the guard has already judged.

    Upstream's check reads the knowledge base's own setting (only me / all members / some
    members), which would refuse a person granted access to an "only me" knowledge base.
    """
    return check if _subject() is None else False


# -- lookups --------------------------------------------------------------------------------


@hooks.filter_("agent.visible")
def _filter_agent_lookup(agent: Agent | None, *, session: Session, **_: Any) -> Agent | None:
    subject = _subject()
    # A workflow-local agent belongs to its workflow App, which governs it.
    if subject is None or agent is None or agent.scope != AgentScope.ROSTER:
        return agent
    account, _, identity = subject
    if PREVIEW_KEY in keys_on_agent(session, agent, account.id, identity):
        return agent
    logger.info("portal-access authorization hid agent %s from account %s", agent.id, account.id)
    return None


@hooks.filter_("app.visible")
def _filter_app_lookup(app: App | None, **_: Any) -> App | None:
    subject = _subject()
    if subject is None or app is None:
        return app
    account, _, identity = subject
    from core.db.session_factory import get_session_maker

    with get_session_maker()() as session:
        if may_view_app(session, app, account.id, identity):
            return app
    logger.info("portal-access authorization hid app %s from account %s", app.id, account.id)
    return None


# -- permission keys ------------------------------------------------------------------------


def _requested_ids(
    one: str | None, resource_type: object, wanted: str, resource_ids: Sequence[str] | None
) -> list[str] | None:
    if one:
        return [str(one)]
    if resource_ids is not None and resource_type is not None and str(resource_type) == wanted:
        return [str(resource_id) for resource_id in resource_ids]
    return None


def _snapshot(held: dict[str, frozenset[str]]) -> ResourcePermissionSnapshot:
    from services.rbac.contracts import ResourcePermissionKeys, ResourcePermissionSnapshot

    return ResourcePermissionSnapshot(
        default_permission_keys=[],
        overrides=[
            ResourcePermissionKeys(resource_id=resource_id, permission_keys=sorted(keys))
            for resource_id, keys in sorted(held.items())
        ],
    )


@hooks.filter_("rbac.my_permissions")
def _filter_my_permissions(
    permissions: MyPermissionsResponse,
    *,
    tenant_id: str,
    account_id: str | None,
    agent_id: str | None = None,
    app_id: str | None = None,
    dataset_id: str | None = None,
    resource_type: object = None,
    resource_ids: Sequence[str] | None = None,
    session: Session | None = None,
    **_: Any,
) -> MyPermissionsResponse:
    """Per-resource keys for apps, agents and knowledge bases.

    Asked about particular resources -- one app, one knowledge base, a batch of either -- only that
    type is worked out and the others come back empty: every caller that names resources reads
    only that type's snapshot, and an empty one can show nothing it should not.
    """
    subject = _subject()
    if subject is None or account_id is None:
        return permissions
    account, current_tenant_id, identity = subject
    if account.id != account_id or current_tenant_id != tenant_id:
        # Asked about somebody else, or another workspace: not what the identity speaks for.
        return permissions
    from services.rbac.contracts import ResourcePermissionKeys, ResourcePermissionSnapshot

    if session is None:
        from core.db.session_factory import session_factory

        with session_factory.create_session() as owned_session:
            return _filter_my_permissions(
                permissions,
                tenant_id=tenant_id,
                account_id=account_id,
                agent_id=agent_id,
                app_id=app_id,
                dataset_id=dataset_id,
                resource_type=resource_type,
                resource_ids=resource_ids,
                session=owned_session,
            )

    workspace_keys = [key for key in permissions.workspace.permission_keys if key != CREATE_KEY]
    if can_create(identity):
        workspace_keys.append(CREATE_KEY)

    agent_ids = _requested_ids(agent_id, resource_type, ResourceType.AGENT.value, resource_ids)
    app_ids = _requested_ids(app_id, resource_type, ResourceType.APP.value, resource_ids)
    dataset_ids = _requested_ids(dataset_id, resource_type, ResourceType.DATASET.value, resource_ids)
    # Nothing named: the whole picture, as the list pages ask for it.
    everything = agent_ids is None and app_ids is None and dataset_ids is None
    admin = _is_admin(account)

    agent_snapshot = ResourcePermissionSnapshot()
    if agent_ids is not None or everything:
        if admin:
            agent_snapshot = ResourcePermissionSnapshot(default_permission_keys=sorted(function_keys(identity)))
        else:
            agent_snapshot = _snapshot(
                effective_keys(session, tenant_id, account.id, identity, ResourceType.AGENT, agent_ids)
            )

    app_snapshot = ResourcePermissionSnapshot()
    if app_ids is not None or everything:
        roster, backing = app_bindings(session, tenant_id, app_ids)
        if admin:
            as_app = sorted(agent_keys_as_app_keys(function_keys(identity)))
            app_snapshot = ResourcePermissionSnapshot(
                default_permission_keys=sorted(ceiling(identity, ResourceType.APP)),
                overrides=[
                    ResourcePermissionKeys(resource_id=resource_id, permission_keys=as_app)
                    for resource_id in sorted(roster)
                ],
            )
        else:
            held = app_keys(session, tenant_id, account.id, identity, app_ids)
            # The runtime App of a workflow-only agent is the embedding workflow's business; it
            # keeps the keys upstream would give it.
            for resource_id in backing:
                held.setdefault(resource_id, frozenset(permissions.app.default_permission_keys))
            app_snapshot = _snapshot(held)

    dataset_snapshot = ResourcePermissionSnapshot()
    if dataset_ids is not None or everything:
        if admin:
            dataset_snapshot = ResourcePermissionSnapshot(
                default_permission_keys=sorted(ceiling(identity, ResourceType.DATASET))
            )
        else:
            dataset_snapshot = _snapshot(
                effective_keys(session, tenant_id, account.id, identity, ResourceType.DATASET, dataset_ids)
            )

    return permissions.model_copy(
        update={
            "workspace": permissions.workspace.model_copy(update={"permission_keys": workspace_keys}),
            "agent": agent_snapshot,
            "app": app_snapshot,
            "dataset": dataset_snapshot,
        }
    )
