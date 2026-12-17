"""
Ownership-based visibility for apps and agents.

The rule, in one sentence: a workspace administrator sees everything, everyone else sees only
what they own.

"Own" means ``App.created_by`` **or** ``App.maintainer``. Reading created_by alone would be
simpler, but ``maintainer`` is the field upstream moves when an app is handed over, so an
app whose author has left the company would become invisible to the very person now
responsible for it. An Agent is owned by whoever created it, or by the owner of the App that
governs it -- for a roster Agent that is its own Agent App, for a workflow-only Agent it is
the parent workflow App (see ``AgentRosterService.peek_authz_app_id``).

Two deliberate escape hatches:

*No account, no scoping.* When there is no authenticated Account -- a Celery task, an inner
API call, the service API acting for an end user -- the filters return their input untouched.
Those paths are outside the console's visibility semantics entirely; failing closed there
would make background jobs disappear their own data rather than protect anything.

*Admins are never scoped.* owner and admin have to be able to audit and hand over what other
people built, which is the whole reason ``maintainer`` exists.

*Apps and agents are portal-access's when it is on.* With ``STAFFOS_PLATFORM_ENABLED`` their
visibility is decided by ``staffos.portal_access`` (ownership *or* a grant), so the handlers below
step aside entirely; applying both would hide everything a person was granted but does not own.

Everything here is reached through ``staffos.hooks``, and gated on
``STAFFOS_DATA_SCOPING_ENABLED`` -- the one StaffOS switch that does not follow
``STAFFOS_ENTERPRISE_MODE``. A deployment that has not written that variable down behaves
exactly like upstream, enterprise mode or not; see ``StaffOSDataScopingConfig`` for why this
one is opt-in on its own.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from models.account import TenantAccountRole
from models.agent import Agent
from models.model import App
from staffos import hooks

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def scoped_account_id() -> str | None:
    """The account id everything must be narrowed to, or ``None`` to impose no restriction.

    ``None`` covers both halves of the escape hatch above: no authenticated Account, or an
    account privileged enough to see the whole workspace.

    The switch is read here, at the single point every caller passes through, rather than at
    registration time: registration is an import side effect, and an import is easy to acquire
    by accident -- a test module, a stray ``from staffos import scoping``. Reading it per call
    also means the deployment's answer is whatever the config says now, not whatever it said
    the first time this module happened to be imported.
    """
    from configs import dify_config
    from libs.login import current_account_with_tenant_optional

    if not dify_config.STAFFOS_DATA_SCOPING_ENABLED:
        return None

    account, tenant_id = current_account_with_tenant_optional()
    if account is None or tenant_id is None:
        return None
    if TenantAccountRole.is_privileged_role(account.role):
        return None
    return account.id


def app_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    """SQL predicate for "this App row belongs to ``account_id``"."""
    return sa.or_(App.created_by == account_id, App.maintainer == account_id)


def agent_owned_by(account_id: str) -> sa.ColumnElement[bool]:
    """SQL predicate for "this Agent row belongs to ``account_id``".

    Correlated on purpose: the App half has to be evaluated against the Agent row of the
    enclosing query, not against a second, unrelated App row.
    """
    return sa.or_(
        Agent.created_by == account_id,
        sa.exists().where(App.id == Agent.app_id, app_owned_by(account_id)).correlate(Agent),
    )


def _portal_access_governs() -> bool:
    from configs import dify_config

    return bool(dify_config.STAFFOS_PLATFORM_ENABLED)


def app_is_visible(app: App | None, account_id: str) -> bool:
    if app is None:
        return False
    return account_id in (app.created_by, app.maintainer)


def agent_is_visible(agent: Agent | None, account_id: str, *, session: Session) -> bool:
    if agent is None:
        return False
    if agent.created_by == account_id:
        return True
    # `app_id` governs the Agent even when the runtime lives in `backing_app_id`: the hidden
    # backing App of a workflow-only Agent carries no access policy of its own.
    governing_app_id = agent.app_id
    if not governing_app_id:
        return False
    row = session.execute(sa.select(App.created_by, App.maintainer).where(App.id == governing_app_id).limit(1)).first()
    if row is None:
        return False
    created_by, maintainer = row
    return account_id in (created_by, maintainer)


@hooks.filter_("app.list_filters")
def _scope_app_list(filters: list[Any], **_: Any) -> list[Any]:
    """Narrow every app list -- workspace apps, agents, recents, starred -- to the caller's own."""
    account_id = scoped_account_id()
    if account_id is None or _portal_access_governs():
        return filters
    return [*filters, app_owned_by(account_id)]


@hooks.filter_("app.visible")
def _scope_app_access(app: App | None, **_: Any) -> App | None:
    """Turn someone else's app into a miss, so upstream raises its own not-found error."""
    account_id = scoped_account_id()
    if account_id is None or app is None or _portal_access_governs():
        return app
    if app_is_visible(app, account_id):
        return app
    logger.info("staffos scoping hid app %s from account %s", app.id, account_id)
    return None


@hooks.filter_("agent.list_stmt")
def _scope_agent_list(stmt: Any, **_: Any) -> Any:
    """Narrow the roster listing and the workflow invite picker to the caller's own agents."""
    account_id = scoped_account_id()
    if account_id is None or _portal_access_governs():
        return stmt
    return stmt.where(agent_owned_by(account_id))


@hooks.filter_("agent.visible")
def _scope_agent_access(agent: Agent | None, *, session: Session, **_: Any) -> Agent | None:
    """Turn someone else's agent into a miss, so upstream raises AgentNotFoundError."""
    account_id = scoped_account_id()
    if account_id is None or agent is None or _portal_access_governs():
        return agent
    if agent_is_visible(agent, account_id, session=session):
        return agent
    logger.info("staffos scoping hid agent %s from account %s", agent.id, account_id)
    return None
