"""The resources a person may manage access to, across every type, and who holds what on them.

What the console's "resource access" page reads: one list per resource type of the Apps, Agents,
Skills and knowledge bases whose grants the signed-in person may change -- their own, or all of
them for a workspace administrator (agents only with the portal-access function for granting) --
each with the grants it carries; and, the other way round, every grant naming one person or
organization, among those same resources.

Only resources that carry grants of their own are listed: Agent Apps follow their agent and the
runtime App of a workflow-only agent belongs to its workflow, as in ``grants.load_resource``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.helper import escape_like_pattern
from models.agent import Agent, AgentScope, AgentStatus
from models.dataset import Dataset
from models.model import App
from models.skill import Skill

from .grants import SubjectGrant
from .identity import VerifiedIdentity
from .models import ResourceGrant, ResourceType
from .policy import (
    ACCESS_CONFIG_KEY,
    agent_app_clause,
    agent_owned_by,
    app_owned_by,
    backing_app_clause,
    dataset_owned_by,
    function_keys,
    is_workspace_admin,
    skill_owned_by,
)

MAX_PAGE_SIZE = 50


@dataclass(frozen=True)
class ManagedResource:
    resource_type: ResourceType
    id: str
    name: str
    updated_at: datetime | None
    grants: tuple[SubjectGrant, ...]


@dataclass(frozen=True)
class SubjectHolding:
    """One grant naming the subject asked about, with the resource it is on."""

    resource_type: ResourceType
    resource_id: str
    resource_name: str
    grant: SubjectGrant


def _columns(resource_type: ResourceType):
    """The (id, display name, updated_at, tenant_id) columns and the base conditions of a type."""
    if resource_type is ResourceType.APP:
        return (
            (App.id, App.name, App.updated_at, App.tenant_id),
            [App.status == "normal", ~agent_app_clause(), ~backing_app_clause()],
        )
    if resource_type is ResourceType.AGENT:
        return (
            (Agent.id, Agent.name, Agent.updated_at, Agent.tenant_id),
            [Agent.scope == AgentScope.ROSTER, Agent.status == AgentStatus.ACTIVE],
        )
    if resource_type is ResourceType.SKILL:
        return (Skill.id, Skill.display_name, Skill.updated_at, Skill.tenant_id), []
    return (Dataset.id, Dataset.name, Dataset.updated_at, Dataset.tenant_id), []


def _owned(resource_type: ResourceType, account_id: str) -> sa.ColumnElement[bool]:
    if resource_type is ResourceType.APP:
        return app_owned_by(account_id)
    if resource_type is ResourceType.AGENT:
        return agent_owned_by(account_id)
    if resource_type is ResourceType.SKILL:
        return skill_owned_by(account_id)
    return dataset_owned_by(account_id)


def _manageable(
    session: Session, tenant_id: str, account_id: str, identity: VerifiedIdentity, resource_type: ResourceType
) -> sa.Select | None:
    """A select of (id, name, updated_at) over what the person may manage; None for nothing at all."""
    if resource_type is ResourceType.AGENT and ACCESS_CONFIG_KEY not in function_keys(identity):
        return None
    (id_column, name_column, updated_column, tenant_column), conditions = _columns(resource_type)
    stmt = sa.select(id_column, name_column, updated_column).where(tenant_column == tenant_id, *conditions)
    if not is_workspace_admin(session, tenant_id, account_id):
        stmt = stmt.where(_owned(resource_type, account_id))
    return stmt


def _grants_by_resource(
    session: Session, tenant_id: str, resource_type: ResourceType, resource_ids: Sequence[str]
) -> dict[str, list[SubjectGrant]]:
    result: dict[str, list[SubjectGrant]] = {resource_id: [] for resource_id in resource_ids}
    if not resource_ids:
        return result
    rows = session.scalars(
        sa.select(ResourceGrant).where(
            ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
            ResourceGrant.tenant_id == tenant_id,
            ResourceGrant.resource_type == resource_type.value,
            ResourceGrant.resource_id.in_(sorted(resource_ids)),
        )
    )
    for row in rows:
        result.setdefault(str(row.resource_id), []).append(_subject_grant(row))
    for grants in result.values():
        grants.sort(key=lambda g: g.subject)
    return result


def _subject_grant(row: ResourceGrant) -> SubjectGrant:
    return SubjectGrant(
        subject_type=row.subject_type,
        subject_id=row.subject_id,
        subject_name=row.subject_name,
        include_descendants=row.include_descendants,
        expires_at=row.expires_at,
        level=row.level,
    )


def managed_resources(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    resource_type: ResourceType,
    *,
    keyword: str = "",
    page: int = 1,
    limit: int = 20,
) -> tuple[list[ManagedResource], int]:
    """One page of the resources of a type whose access this person manages, and how many there are."""
    stmt = _manageable(session, tenant_id, account_id, identity, resource_type)
    if stmt is None:
        return [], 0
    (_, name_column, updated_column, _), _ = _columns(resource_type)
    keyword = keyword.strip()[:64]
    if keyword:
        stmt = stmt.where(name_column.ilike(f"%{escape_like_pattern(keyword)}%", escape="\\"))
    total = session.scalar(sa.select(sa.func.count()).select_from(stmt.subquery())) or 0
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    rows = session.execute(stmt.order_by(updated_column.desc()).offset((max(page, 1) - 1) * limit).limit(limit)).all()
    grants = _grants_by_resource(session, tenant_id, resource_type, [str(row[0]) for row in rows])
    return [
        ManagedResource(resource_type, str(row[0]), row[1] or "", row[2], tuple(grants.get(str(row[0]), [])))
        for row in rows
    ], int(total)


def subject_holdings(
    session: Session,
    tenant_id: str,
    account_id: str,
    identity: VerifiedIdentity,
    subject_type: str,
    subject_id: str,
) -> list[SubjectHolding]:
    """Every grant naming exactly this subject, on the resources this person manages.

    Only grants that name the subject itself: what a person reaches through an organization is
    listed under that organization.
    """
    result: list[SubjectHolding] = []
    for resource_type in ResourceType:
        stmt = _manageable(session, tenant_id, account_id, identity, resource_type)
        if stmt is None:
            continue
        managed = stmt.subquery()
        rows = session.execute(
            sa.select(ResourceGrant, managed.c[1])
            .join(managed, managed.c[0] == ResourceGrant.resource_id)
            .where(
                ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
                ResourceGrant.tenant_id == tenant_id,
                ResourceGrant.resource_type == resource_type.value,
                ResourceGrant.subject_type == subject_type,
                ResourceGrant.subject_id == subject_id,
            )
        ).all()
        result.extend(
            SubjectHolding(resource_type, str(row.resource_id), name or "", _subject_grant(row)) for row, name in rows
        )
    return sorted(result, key=lambda h: (h.resource_type.value, h.resource_name, h.resource_id))
