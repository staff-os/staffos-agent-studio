"""Who may do what to which App, Agent, Skill or knowledge base (dataset).

The rule, for one resource and one person::

    keys(person, resource) =
          everything                       if the person is a workspace owner/admin
                                           or owns the resource
          the keys of the best level       if an unexpired grant names the person, one of their
                                           organizations, or an organization above one of theirs
                                           with "including everything below" set
          nothing                          otherwise

and, for agents only, intersected with the portal-access functions in the person's session.

**Levels.** A grant is ``view`` or ``edit`` (``models.GrantLevel``); ``LEVEL_KEYS`` spells out, in
upstream's own permission keys, what each level lets a person do with each type of resource.
``view`` is seeing it listed, opening it read-only and trying it out; ``edit`` adds changing,
publishing, its logs, its API access and exporting it. Neither includes deleting the resource or
managing who may reach it -- those stay with its owners and the workspace administrators.

**Ownership** is the rule data scoping already uses (``staffos.scoping.visibility``): an App's
creator or maintainer, an Agent's creator or the owner of the App that governs it, a Skill's
creator, a knowledge base's creator or maintainer. Owners need no grant row, so everything that
existed before this feature keeps working for the person who built it.

**Function codes** are the portal-access half of the intersection, for agents: they come from the
application's functions in the person's gateway session, so portal-access administrators decide who
may use an agent action at all, and grants here decide on which agents. A code missing from the
snapshot denies the action everywhere -- including on agents the person owns. Apps and Skills have
no function codes of their own in portal-access; their grants alone decide. Neither do knowledge
bases.

**Agent Apps** -- the App behind a roster Agent -- are not resources of their own here: they follow
their Agent. The hidden runtime App of a workflow-only Agent belongs to the workflow that embeds
it, and is left to whatever the rest of the product decides.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from models.account import TenantAccountJoin, TenantAccountRole
from models.agent import Agent, AgentScope
from models.dataset import Dataset
from models.model import App
from models.skill import Skill

from .identity import VerifiedIdentity
from .models import GrantLevel, ResourceGrant, ResourceType, SubjectType

PREVIEW_KEY = "agent.acl.preview"
ACCESS_CONFIG_KEY = "agent.acl.access_config"
CREATE_KEY = "agent.create"

# Every agent-scoped permission key upstream defines, mapped to the portal-access function that
# must be present for it. Kept in the order upstream lists them; ``test_policy`` holds this table
# to upstream's own list so a key added there cannot go unmapped here.
AGENT_FUNCTION_CODES: dict[str, str] = {
    "agent.acl.preview": "agentstudio:agent:read",
    "agent.acl.edit": "agentstudio:agent:edit",
    "agent.acl.test_and_run": "agentstudio:agent:debug",
    "agent.acl.release_and_version": "agentstudio:agent:publish",
    "agent.acl.access_point_view": "agentstudio:agent:read",
    "agent.acl.access_point_manage": "agentstudio:agent:api-manage",
    "agent.acl.log_manage": "agentstudio:agent:logs",
    "agent.acl.monitor": "agentstudio:agent:monitor",
    "agent.acl.access_config": "agentstudio:agent:grant",
    "agent.acl.import_export_dsl": "agentstudio:agent:export",
    "agent.acl.delete": "agentstudio:agent:delete",
}
AGENT_KEYS: tuple[str, ...] = tuple(AGENT_FUNCTION_CODES)

APP_PREVIEW_KEY = "app.acl.preview"
APP_ACCESS_CONFIG_KEY = "app.acl.access_config"
# Every app-scoped permission key upstream defines; ``test_policy`` holds it to upstream's list.
APP_KEYS: tuple[str, ...] = (
    "app.acl.preview",
    "app.acl.view_layout",
    "app.acl.test_and_run",
    "app.acl.edit",
    "app.acl.import_export_dsl",
    "app.acl.delete",
    "app.acl.release_and_version",
    "app.acl.monitor",
    "app.acl.access_config",
    "app.acl.tracing_config",
    "app.acl.log_and_annotation",
    "app.acl.access_point_manage",
    "app.acl.access_point_view",
)

SKILL_VIEW_KEY = "skill.view"
SKILL_EDIT_KEY = "skill.edit"
SKILL_PUBLISH_KEY = "skill.publish"
SKILL_DELETE_KEY = "skill.delete"
SKILL_KEYS: tuple[str, ...] = (SKILL_VIEW_KEY, SKILL_EDIT_KEY, SKILL_PUBLISH_KEY, SKILL_DELETE_KEY)

DATASET_PREVIEW_KEY = "dataset.acl.preview"
DATASET_READONLY_KEY = "dataset.acl.readonly"
DATASET_EDIT_KEY = "dataset.acl.edit"
DATASET_DELETE_KEY = "dataset.acl.delete"
DATASET_API_KEY_MANAGE_KEY = "dataset.api_key.manage"
# The keys upstream puts in a knowledge base owner's snapshot; ``test_policy`` holds it to that list.
# ``dataset.api_key.manage`` is not an ``acl`` key upstream but rides in the same per-dataset list.
DATASET_KEYS: tuple[str, ...] = (
    DATASET_PREVIEW_KEY,
    DATASET_READONLY_KEY,
    DATASET_EDIT_KEY,
    "dataset.acl.import_export_dsl",
    "dataset.acl.pipeline_test",
    "dataset.acl.document_download",
    "dataset.acl.retrieval_recall",
    "dataset.acl.use",
    "dataset.acl.delete_file",
    "dataset.acl.pipeline_release",
    DATASET_DELETE_KEY,
    "dataset.acl.access_config",
    DATASET_API_KEY_MANAGE_KEY,
)

_AGENT_VIEW = frozenset(
    {"agent.acl.preview", "agent.acl.access_point_view", "agent.acl.test_and_run", "agent.acl.monitor"}
)
_APP_VIEW = frozenset(
    {"app.acl.preview", "app.acl.view_layout", "app.acl.test_and_run", "app.acl.monitor", "app.acl.access_point_view"}
)
# Upstream files hit testing (recall) under ``pipeline_test``: it reads, so it belongs to viewing.
# ``use`` is picking the knowledge base for an app.
_DATASET_VIEW = frozenset(
    {
        DATASET_PREVIEW_KEY,
        DATASET_READONLY_KEY,
        "dataset.acl.retrieval_recall",
        "dataset.acl.pipeline_test",
        "dataset.acl.document_download",
        "dataset.acl.use",
    }
)
LEVEL_KEYS: Mapping[ResourceType, Mapping[GrantLevel, frozenset[str]]] = {
    ResourceType.AGENT: {
        GrantLevel.VIEW: _AGENT_VIEW,
        GrantLevel.EDIT: _AGENT_VIEW
        | {
            "agent.acl.edit",
            "agent.acl.release_and_version",
            "agent.acl.access_point_manage",
            "agent.acl.log_manage",
            "agent.acl.import_export_dsl",
        },
    },
    ResourceType.APP: {
        GrantLevel.VIEW: _APP_VIEW,
        GrantLevel.EDIT: _APP_VIEW
        | {
            "app.acl.edit",
            "app.acl.import_export_dsl",
            "app.acl.release_and_version",
            "app.acl.tracing_config",
            "app.acl.log_and_annotation",
            "app.acl.access_point_manage",
        },
    },
    ResourceType.SKILL: {
        GrantLevel.VIEW: frozenset({SKILL_VIEW_KEY}),
        GrantLevel.EDIT: frozenset({SKILL_VIEW_KEY, SKILL_EDIT_KEY, SKILL_PUBLISH_KEY}),
    },
    ResourceType.DATASET: {
        GrantLevel.VIEW: _DATASET_VIEW,
        GrantLevel.EDIT: _DATASET_VIEW
        | {
            DATASET_EDIT_KEY,
            "dataset.acl.import_export_dsl",
            "dataset.acl.delete_file",
            "dataset.acl.pipeline_release",
            DATASET_API_KEY_MANAGE_KEY,
        },
    },
}
FULL_KEYS: Mapping[ResourceType, frozenset[str]] = {
    ResourceType.AGENT: frozenset(AGENT_KEYS),
    ResourceType.APP: frozenset(APP_KEYS),
    ResourceType.SKILL: frozenset(SKILL_KEYS),
    ResourceType.DATASET: frozenset(DATASET_KEYS),
}
# The key without which the resource is not shown at all.
VIEW_KEYS: Mapping[ResourceType, str] = {
    ResourceType.AGENT: PREVIEW_KEY,
    ResourceType.APP: APP_PREVIEW_KEY,
    ResourceType.SKILL: SKILL_VIEW_KEY,
    ResourceType.DATASET: DATASET_PREVIEW_KEY,
}
_LEVEL_RANK = {GrantLevel.VIEW: 1, GrantLevel.EDIT: 2}

CREATE_FUNCTION_CODE = "agentstudio:agent:create"
# Holders join the workspace as admin rather than editor: model credentials, plugins and members
# are admin-only in Dify, and with password sign-in off somebody arriving through the gateway has
# to be able to do them.
WORKSPACE_ADMIN_FUNCTION_CODE = "agentstudio:workspace:admin"


def function_keys(identity: VerifiedIdentity) -> frozenset[str]:
    """The agent keys the person's portal-access roles allow at all."""
    return frozenset(key for key, code in AGENT_FUNCTION_CODES.items() if code in identity.function_codes)


def ceiling(identity: VerifiedIdentity, resource_type: ResourceType) -> frozenset[str]:
    """The most anybody -- owner, admin -- may hold on this type of resource."""
    if resource_type is ResourceType.AGENT:
        return function_keys(identity)
    return FULL_KEYS[resource_type]


def level_keys(identity: VerifiedIdentity, resource_type: ResourceType, level: str) -> frozenset[str]:
    return LEVEL_KEYS[resource_type][GrantLevel(level)] & ceiling(identity, resource_type)


def can_create(identity: VerifiedIdentity) -> bool:
    return CREATE_FUNCTION_CODE in identity.function_codes


def is_workspace_admin(session: Session, tenant_id: str, account_id: str) -> bool:
    role = session.scalar(
        sa.select(TenantAccountJoin.role).where(
            TenantAccountJoin.tenant_id == tenant_id, TenantAccountJoin.account_id == account_id
        )
    )
    return bool(role) and TenantAccountRole.is_privileged_role(TenantAccountRole(role))


# -- subjects -------------------------------------------------------------------------------


def subject_clause(identity: VerifiedIdentity) -> sa.ColumnElement[bool]:
    """Grant rows naming this person, directly or through an organization."""
    clauses: list[sa.ColumnElement[bool]] = [
        sa.and_(ResourceGrant.subject_type == SubjectType.USER, ResourceGrant.subject_id == identity.external_user_id)
    ]
    if identity.org_ids:
        # A grant on the person's own organization applies whether or not it reaches downwards.
        clauses.append(
            sa.and_(
                ResourceGrant.subject_type == SubjectType.ORG, ResourceGrant.subject_id.in_(sorted(identity.org_ids))
            )
        )
    above = identity.org_ancestor_ids - identity.org_ids
    if above:
        # A grant further up reaches the person only if it was given "including everything below".
        clauses.append(
            sa.and_(
                ResourceGrant.subject_type == SubjectType.ORG,
                ResourceGrant.include_descendants.is_(True),
                ResourceGrant.subject_id.in_(sorted(above)),
            )
        )
    return sa.or_(*clauses)


def active_grant_clause(
    tenant_id: str, resource_type: ResourceType, identity: VerifiedIdentity
) -> sa.ColumnElement[bool]:
    return sa.and_(
        ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
        ResourceGrant.tenant_id == tenant_id,
        ResourceGrant.resource_type == resource_type.value,
        sa.or_(ResourceGrant.expires_at.is_(None), ResourceGrant.expires_at > naive_utc_now()),
        subject_clause(identity),
    )


def grant_exists(
    tenant_id: str, resource_type: ResourceType, identity: VerifiedIdentity, resource_id_column
) -> sa.ColumnElement[bool]:
    """Correlated on the enclosing resource row: some grant of any level reaches this person."""
    return sa.exists().where(
        ResourceGrant.resource_id == resource_id_column, active_grant_clause(tenant_id, resource_type, identity)
    )


# -- ownership ------------------------------------------------------------------------------


def agent_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    """Correlated on the enclosing Agent row; same rule as data scoping."""
    return sa.or_(
        Agent.created_by == account_id,
        sa.exists()
        .where(App.id == Agent.app_id, sa.or_(App.created_by == account_id, App.maintainer == account_id))
        .correlate(Agent),
    )


def app_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    return sa.or_(App.created_by == account_id, App.maintainer == account_id)


def skill_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    return Skill.created_by == account_id


def dataset_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    return sa.or_(Dataset.created_by == account_id, Dataset.maintainer == account_id)


def _ownership_select(tenant_id: str, resource_type: ResourceType, account_id: str):
    if resource_type is ResourceType.AGENT:
        return sa.select(Agent.id).where(Agent.tenant_id == tenant_id, agent_owned_by(account_id)), Agent.id
    if resource_type is ResourceType.APP:
        return sa.select(App.id).where(App.tenant_id == tenant_id, app_owned_by(account_id)), App.id
    if resource_type is ResourceType.DATASET:
        return (
            sa.select(Dataset.id).where(Dataset.tenant_id == tenant_id, dataset_owned_by(account_id)),
            Dataset.id,
        )
    return sa.select(Skill.id).where(Skill.tenant_id == tenant_id, skill_owned_by(account_id)), Skill.id


def owned_ids(
    session: Session,
    tenant_id: str,
    resource_type: ResourceType,
    account_id: str,
    resource_ids: Collection[str] | None,
) -> set[str]:
    stmt, id_column = _ownership_select(tenant_id, resource_type, account_id)
    if resource_ids is not None:
        if not resource_ids:
            return set()
        stmt = stmt.where(id_column.in_(sorted(resource_ids)))
    return {str(resource_id) for resource_id in session.scalars(stmt)}


# -- effective keys -------------------------------------------------------------------------


def granted_levels(
    session: Session,
    tenant_id: str,
    resource_type: ResourceType,
    identity: VerifiedIdentity,
    resource_ids: Collection[str] | None = None,
) -> dict[str, GrantLevel]:
    """Resource id -> the best level any grant gives this person (before any ceiling)."""
    stmt = sa.select(ResourceGrant.resource_id, ResourceGrant.level).where(
        active_grant_clause(tenant_id, resource_type, identity)
    )
    if resource_ids is not None:
        if not resource_ids:
            return {}
        stmt = stmt.where(ResourceGrant.resource_id.in_(sorted(resource_ids)))
    result: dict[str, GrantLevel] = {}
    for resource_id, raw_level in session.execute(stmt):
        try:
            level = GrantLevel(raw_level)
        except ValueError:
            continue
        current = result.get(str(resource_id))
        if current is None or _LEVEL_RANK[level] > _LEVEL_RANK[current]:
            result[str(resource_id)] = level
    return result


def effective_keys(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    resource_type: ResourceType,
    resource_ids: Collection[str] | None = None,
) -> dict[str, frozenset[str]]:
    """Resource id -> keys this person holds, for the given resources or every one they reach.

    With ``resource_ids=None`` the answer covers every resource of the type the person owns or
    was granted, and one absent from it is one they hold nothing on. Workspace admins are not
    enumerated here -- see ``ceiling`` -- because they hold the same keys on every resource.
    """
    top = ceiling(identity, resource_type)
    if not top:
        return {}
    result: dict[str, frozenset[str]] = {}
    for resource_id in owned_ids(session, tenant_id, resource_type, account_id, resource_ids):
        result[resource_id] = top
    for resource_id, level in granted_levels(session, tenant_id, resource_type, identity, resource_ids).items():
        if resource_id in result:
            continue
        held = level_keys(identity, resource_type, level)
        if held:
            result[resource_id] = held
    return result


def keys_on(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    resource_type: ResourceType,
    resource_id: str,
) -> frozenset[str]:
    if is_workspace_admin(session, tenant_id, account_id):
        return ceiling(identity, resource_type)
    held = effective_keys(session, tenant_id, account_id, identity, resource_type, [resource_id])
    return held.get(resource_id, frozenset())


def keys_on_agent(session: Session, agent: Agent, account_id: str, identity: VerifiedIdentity) -> frozenset[str]:
    return keys_on(session, agent.tenant_id, account_id, identity, ResourceType.AGENT, agent.id)


def allowed(session: Session, agent: Agent, account_id: str, identity: VerifiedIdentity, key: str) -> bool:
    return key in keys_on_agent(session, agent, account_id, identity)


def can_manage(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    resource_type: ResourceType,
    resource_id: str,
) -> bool:
    """Whether this person may change who reaches the resource: its owners and the admins.

    On an agent, also only with the portal-access function for it.
    """
    if resource_type is ResourceType.AGENT and ACCESS_CONFIG_KEY not in function_keys(identity):
        return False
    if is_workspace_admin(session, tenant_id, account_id):
        return True
    return resource_id in owned_ids(session, tenant_id, resource_type, account_id, [resource_id])


# -- apps -----------------------------------------------------------------------------------


def _roster_agent_of_app() -> sa.ColumnElement[bool]:
    return sa.and_(Agent.tenant_id == App.tenant_id, Agent.app_id == App.id, Agent.scope == AgentScope.ROSTER)


def agent_app_clause() -> sa.ColumnElement[bool]:
    """For a select over App: the App is an Agent App, i.e. a roster Agent is governed by it."""
    return sa.exists().where(_roster_agent_of_app()).correlate(App)


def backing_app_clause() -> sa.ColumnElement[bool]:
    """For a select over App: the hidden runtime App of a workflow-only Agent."""
    return (
        sa.exists()
        .where(
            Agent.tenant_id == App.tenant_id,
            Agent.backing_app_id == App.id,
            Agent.scope == AgentScope.WORKFLOW_ONLY,
        )
        .correlate(App)
    )


def visible_agents_clause(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> sa.ColumnElement[bool]:
    """For a select over Agent: the agents this person may see listed (owned or granted)."""
    if PREVIEW_KEY not in function_keys(identity):
        return sa.false()
    return sa.or_(agent_owned_by(account_id), grant_exists(tenant_id, ResourceType.AGENT, identity, Agent.id))


def visible_apps_clause(
    tenant_id: str, account_id: str, identity: VerifiedIdentity, *, admin: bool = False
) -> sa.ColumnElement[bool]:
    """For a select over App: the Apps this person may see listed.

    Agent Apps follow their agent; workflow-only runtime Apps are left alone; every other App is
    shown to its owners and to the people granted it -- or, for an admin, always.
    """
    if admin:
        agent_visible: sa.ColumnElement[bool] = sa.true() if PREVIEW_KEY in function_keys(identity) else sa.false()
        plain_visible: sa.ColumnElement[bool] = sa.true()
    else:
        agent_visible = (
            sa.exists()
            .where(_roster_agent_of_app(), visible_agents_clause(tenant_id, account_id, identity))
            .correlate(App)
        )
        plain_visible = sa.or_(
            app_owned_by(account_id),
            backing_app_clause(),
            grant_exists(tenant_id, ResourceType.APP, identity, App.id),
        )
    return sa.or_(sa.and_(agent_app_clause(), agent_visible), sa.and_(~agent_app_clause(), plain_visible))


def app_bindings(session: Session, tenant_id: str, app_ids: Collection[str] | None) -> tuple[dict[str, str], set[str]]:
    """(App id -> its roster Agent id, ids of workflow-only runtime Apps) among ``app_ids``."""
    stmt = sa.select(Agent.id, Agent.app_id, Agent.backing_app_id, Agent.scope).where(Agent.tenant_id == tenant_id)
    if app_ids is not None:
        if not app_ids:
            return {}, set()
        ids = sorted(app_ids)
        stmt = stmt.where(sa.or_(Agent.app_id.in_(ids), Agent.backing_app_id.in_(ids)))
    roster: dict[str, str] = {}
    backing: set[str] = set()
    for agent_id, app_id, backing_app_id, scope in session.execute(stmt):
        if scope == AgentScope.ROSTER and app_id:
            roster[str(app_id)] = str(agent_id)
        elif scope == AgentScope.WORKFLOW_ONLY and backing_app_id:
            backing.add(str(backing_app_id))
    return roster, backing


def agent_keys_as_app_keys(keys: Collection[str]) -> frozenset[str]:
    """An Agent App's app keys, read off its agent's: the same action under the app's name."""
    renamed = {"log_manage": "log_and_annotation"}
    result: set[str] = set()
    for key in keys:
        action = key.removeprefix("agent.acl.")
        app_key = f"app.acl.{renamed.get(action, action)}"
        if app_key in FULL_KEYS[ResourceType.APP]:
            result.add(app_key)
    if APP_PREVIEW_KEY in result:
        result.add("app.acl.view_layout")
    return frozenset(result)


def app_keys(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    app_ids: Collection[str] | None = None,
) -> dict[str, frozenset[str]]:
    """App id -> app keys this person holds, Agent Apps answered through their agent.

    Workflow-only runtime Apps are not answered at all; the caller decides what they get.
    """
    roster, backing = app_bindings(session, tenant_id, app_ids)
    result = {
        app_id: keys
        for app_id, keys in effective_keys(session, tenant_id, account_id, identity, ResourceType.APP, app_ids).items()
        if app_id not in roster and app_id not in backing
    }
    agent_ids = None if app_ids is None else [roster[app_id] for app_id in app_ids if app_id in roster]
    agent_held = effective_keys(session, tenant_id, account_id, identity, ResourceType.AGENT, agent_ids)
    for app_id, agent_id in roster.items():
        if agent_id in agent_held:
            result[app_id] = agent_keys_as_app_keys(agent_held[agent_id])
    return result


def may_view_app(session: Session, app: App, account_id: str, identity: VerifiedIdentity) -> bool:
    roster, backing = app_bindings(session, app.tenant_id, [app.id])
    if app.id in backing:
        return True
    if app.id in roster:
        agent = session.get(Agent, roster[app.id])
        return agent is not None and PREVIEW_KEY in keys_on_agent(session, agent, account_id, identity)
    keys = keys_on(session, app.tenant_id, account_id, identity, ResourceType.APP, app.id)
    return APP_PREVIEW_KEY in keys


# -- skills ---------------------------------------------------------------------------------


def visible_skills_clause(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> sa.ColumnElement[bool]:
    """For a select over Skill: the Skills this person may see listed (owned or granted)."""
    return sa.or_(skill_owned_by(account_id), grant_exists(tenant_id, ResourceType.SKILL, identity, Skill.id))


# -- knowledge bases ------------------------------------------------------------------------


def visible_datasets_clause(tenant_id: str, account_id: str, identity: VerifiedIdentity) -> sa.ColumnElement[bool]:
    """For a select over Dataset: the knowledge bases this person may see listed (owned or granted).

    Upstream's own visibility setting on the knowledge base (only me / all members / some members)
    is not consulted: with portal-access on, grants are the one rule.
    """
    return sa.or_(dataset_owned_by(account_id), grant_exists(tenant_id, ResourceType.DATASET, identity, Dataset.id))
