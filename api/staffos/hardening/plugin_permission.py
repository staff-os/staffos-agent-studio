"""Plugin installs default to owners and admins on an enterprise deployment.

Upstream keeps who may install and debug plugins in one row per workspace
(``account_plugin_permissions``), and a workspace with no row lets everyone do both --
``plugin_permission_required`` says so in as many words. On this deployment every portal user
joins as an editor, so that default means anyone who can sign in can upload a package and have
the plugin daemon run it.

So the first plugin request a workspace makes writes the row an admin would have written by
opening the plugin settings and choosing "admins" for installs and "nobody" for debugging. It is
an ordinary row: the settings page shows it, and an admin who wants something else saves a
different choice there. A row that already exists is never touched, whoever wrote it.

Why a ``before_request`` rather than an edit to the decorator: every route the decorator guards
sits under ``/workspaces/current/plugin/``, and so does the settings page's own fetch. A check
scoped to that prefix runs ahead of all of them, which is the whole guarantee needed -- the row
exists before the first decision is made from it -- and upstream's decorator, its settings
endpoint and their tests stay exactly as shipped.

Turning the switch off later does not take the rows back. They are settings the deployment now
has, not something this module applies on every request.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from flask import request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from configs import dify_config
from core.db.session_factory import get_session_maker
from libs.login import current_account_with_tenant_optional
from models.account import TenantPluginDebugPermission, TenantPluginInstallPermission, TenantPluginPermission

logger = logging.getLogger(__name__)

# Every route ``plugin_permission_required`` guards, and the permission fetch the settings page
# makes, sits under this path on the console blueprint.
PLUGIN_ROUTE_MARKER = "/workspaces/current/plugin/"

ENTERPRISE_INSTALL_PERMISSION = TenantPluginInstallPermission.ADMINS
ENTERPRISE_DEBUG_PERMISSION = TenantPluginDebugPermission.NOBODY

# Workspaces this process has already seen with a row. A row is never deleted by anything in the
# product, so once seen it does not need asking about again; a restart costs one query per
# workspace.
_settled: set[str] = set()


def ensure_enterprise_default(session_factory: Callable[[], Session], tenant_id: str) -> bool:
    """Write the enterprise default for a workspace that has no plugin permission row.

    Returns True only when this call wrote it. A row that exists is left alone; so is one another
    process writes between the check and the insert -- the table is unique on ``tenant_id``, and
    losing that race means the row we wanted is there.
    """
    with session_factory() as session:
        existing = session.scalar(
            select(TenantPluginPermission.id).where(TenantPluginPermission.tenant_id == tenant_id).limit(1)
        )
        if existing is not None:
            return False

        session.add(
            TenantPluginPermission(
                tenant_id=tenant_id,
                install_permission=ENTERPRISE_INSTALL_PERMISSION,
                debug_permission=ENTERPRISE_DEBUG_PERMISSION,
            )
        )
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return False
    return True


def before_request() -> None:
    """Make sure the signed-in workspace has a plugin permission row before a plugin route runs."""
    if not dify_config.STAFFOS_PLUGIN_PERMISSION_HARDENED:
        return
    if request.blueprint != "console" or PLUGIN_ROUTE_MARKER not in request.path:
        return

    account, tenant_id = current_account_with_tenant_optional()
    if account is None or not tenant_id or tenant_id in _settled:
        # Not signed in: the route's own login check answers that, not this module.
        return

    if ensure_enterprise_default(get_session_maker(), tenant_id):
        logger.info(
            "staffos plugin permissions: workspace %s had none, set installs to %s and debugging to %s",
            tenant_id,
            ENTERPRISE_INSTALL_PERMISSION.value,
            ENTERPRISE_DEBUG_PERMISSION.value,
        )
    _settled.add(tenant_id)
