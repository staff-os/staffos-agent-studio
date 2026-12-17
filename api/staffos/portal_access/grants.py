"""Reading and changing the grants on Apps, Agents, Skills and knowledge bases.

The console edits a resource's grants as a whole -- the list of subjects, each with its level
(``view`` or ``edit``), its "including everything below" flag and its expiry -- and saves the
whole list back. ``replace`` turns that into rows, under these rules:

* **Only the resource's owners and the workspace administrators manage its grants** (and, on an
  agent, only with the portal-access function for it; see ``policy.can_manage``). Managing access is
  never itself granted: delegating it would let a grant spread further than the owner decided.
* **Subjects named for the first time are looked up in portal-access as the grantor**, and the save
  is refused if any of them is outside what the grantor can see.
* **Saves do not overwrite each other.** The list carries a version derived from its content; a
  save against a version that is no longer current is refused, and the console reloads.

Every successful save writes an audit row with the list before and after.

``change_many`` is the same for several resources at once, as the console's resource access page
sends it: the same people and organizations, at the same level, added to (or taken off) each of
them, every resource checked and audited on its own. It merges rather than replaces, so it needs
no version: it never drops a grant it was not asked to.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from models.agent import Agent, AgentScope
from models.dataset import Dataset
from models.model import App
from models.skill import Skill
from staffos.platform.gateway import StaffOSGatewayClient

from .directory import resolve_new_subjects
from .gateway import GatewayRejectedError, identifier
from .identity import GatewayCredentials, VerifiedIdentity
from .models import GrantLevel, ResourceGrant, ResourceGrantAudit, ResourceType, SubjectType
from .policy import app_bindings, can_manage

MAX_SUBJECTS = 500
MAX_BATCH_RESOURCES = 100
LEVELS: tuple[str, ...] = tuple(level.value for level in GrantLevel)


class GrantError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Resource:
    """One App, Agent, Skill or knowledge base that can carry grants, as this module knows it."""

    resource_type: ResourceType
    id: str
    tenant_id: str
    name: str


@dataclass(frozen=True)
class SubjectGrant:
    subject_type: str
    subject_id: str
    subject_name: str
    include_descendants: bool
    expires_at: datetime | None
    level: str

    @property
    def subject(self) -> tuple[str, str]:
        return (self.subject_type, self.subject_id)

    def to_dict(self) -> dict[str, object]:
        return {
            "subject_type": self.subject_type,
            "subject_id": self.subject_id,
            "subject_name": self.subject_name,
            "include_descendants": self.include_descendants,
            "expires_at": _iso(self.expires_at),
            "level": self.level,
        }


def _iso(value: datetime | None) -> str | None:
    return value.replace(tzinfo=UTC).isoformat() if value else None


_MODELS: dict[ResourceType, type[Agent] | type[App] | type[Skill] | type[Dataset]] = {
    ResourceType.AGENT: Agent,
    ResourceType.APP: App,
    ResourceType.SKILL: Skill,
    ResourceType.DATASET: Dataset,
}


def load_resource(session: Session, tenant_id: str, resource_type: ResourceType, resource_id: str) -> Resource | None:
    """A resource of this workspace that carries grants of its own, or None.

    Workflow-local agents belong to their workflow App, and Agent Apps to their agent, so neither
    is a resource here.
    """
    if resource_type is ResourceType.AGENT:
        agent = session.scalar(
            sa.select(Agent)
            .where(Agent.tenant_id == tenant_id, Agent.id == resource_id, Agent.scope == AgentScope.ROSTER)
            .limit(1)
        )
        return None if agent is None else Resource(resource_type, str(agent.id), agent.tenant_id, agent.name)
    if resource_type is ResourceType.APP:
        app = session.scalar(
            sa.select(App).where(App.tenant_id == tenant_id, App.id == resource_id, App.status == "normal").limit(1)
        )
        if app is None:
            return None
        roster, backing = app_bindings(session, tenant_id, [str(app.id)])
        if roster or backing:
            return None
        return Resource(resource_type, str(app.id), app.tenant_id, app.name)
    if resource_type is ResourceType.DATASET:
        dataset = session.scalar(
            sa.select(Dataset).where(Dataset.tenant_id == tenant_id, Dataset.id == resource_id).limit(1)
        )
        return None if dataset is None else Resource(resource_type, str(dataset.id), dataset.tenant_id, dataset.name)
    skill = session.scalar(sa.select(Skill).where(Skill.tenant_id == tenant_id, Skill.id == resource_id).limit(1))
    return None if skill is None else Resource(resource_type, str(skill.id), skill.tenant_id, skill.display_name)


def _require_manager(session: Session, resource: Resource, account_id: str, identity: VerifiedIdentity) -> None:
    if not can_manage(session, resource.tenant_id, account_id, identity, resource.resource_type, resource.id):
        raise GrantError(403, "forbidden", "only the owners and the workspace administrators manage access")


def view(session: Session, resource: Resource, *, account_id: str, identity: VerifiedIdentity) -> dict[str, object]:
    """What the access page shows: the list and its version."""
    _require_manager(session, resource, account_id, identity)
    return serialise(current(session, resource))


def serialise(grants: list[SubjectGrant]) -> dict[str, object]:
    return {"grants": [g.to_dict() for g in grants], "version": version(grants), "levels": list(LEVELS)}


def _rows_of(resource: Resource):
    return sa.select(ResourceGrant).where(
        ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
        ResourceGrant.tenant_id == resource.tenant_id,
        ResourceGrant.resource_type == resource.resource_type.value,
        ResourceGrant.resource_id == resource.id,
    )


def current(session: Session, resource: Resource) -> list[SubjectGrant]:
    rows = session.scalars(_rows_of(resource)).all()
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


def version(grants: list[SubjectGrant]) -> str:
    canonical = json.dumps(
        [
            [g.subject_type, g.subject_id, g.include_descendants, _iso(g.expires_at), g.level]
            for g in sorted(grants, key=lambda g: g.subject)
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def parse(payload: object, *, levels: tuple[str, ...] = LEVELS) -> list[SubjectGrant]:
    """The console's list, validated for shape. Names are filled in later, from the directory.

    ``levels`` is for lists kept in the same table under a resource type of their own, whose rows
    carry a level of their own (``webapp``).
    """
    if not isinstance(payload, list):
        raise GrantError(400, "invalid_grants", "grants must be a list")
    if len(payload) > MAX_SUBJECTS:
        raise GrantError(400, "invalid_grants", f"at most {MAX_SUBJECTS} subjects per resource")
    result: dict[tuple[str, str], SubjectGrant] = {}
    for item in payload:
        if not isinstance(item, dict):
            raise GrantError(400, "invalid_grants", "each grant must be an object")
        subject_type = item.get("subject_type")
        if subject_type not in (SubjectType.USER, SubjectType.ORG):
            raise GrantError(400, "invalid_grants", "subject_type must be user or org")
        try:
            subject_id = identifier(item.get("subject_id"))
        except GatewayRejectedError:
            raise GrantError(400, "invalid_grants", "subject_id is malformed") from None
        level = item.get("level")
        if level not in levels:
            raise GrantError(400, "invalid_grants", f"level must be one of {', '.join(levels)}")
        if (subject_type, subject_id) in result:
            raise GrantError(400, "invalid_grants", "a subject appears twice")
        result[(subject_type, subject_id)] = SubjectGrant(
            subject_type=subject_type,
            subject_id=subject_id,
            subject_name="",
            include_descendants=item.get("include_descendants") is True and subject_type == SubjectType.ORG,
            expires_at=_parse_expiry(item.get("expires_at")),
            level=level,
        )
    return list(result.values())


def _parse_expiry(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise GrantError(400, "invalid_grants", "expires_at must be an ISO 8601 string")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise GrantError(400, "invalid_grants", "expires_at must be an ISO 8601 string") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def replace(
    session: Session,
    resource: Resource,
    *,
    account_id: str,
    identity: VerifiedIdentity,
    credentials: GatewayCredentials,
    client: StaffOSGatewayClient,
    payload: object,
    expected_version: str | None,
) -> list[SubjectGrant]:
    _require_manager(session, resource, account_id, identity)

    # Serialise saves on the resource row, so two saves against the same version cannot both pass.
    model = _MODELS[resource.resource_type]
    session.execute(sa.select(model.id).where(model.id == resource.id).with_for_update())
    before = current(session, resource)
    if not expected_version or expected_version != version(before):
        raise GrantError(412, "grants_changed", "the grants changed since they were loaded; reload and try again")

    wanted = parse(payload)
    # An expiry already in the past is fine on a row left as it was -- it has simply lapsed --
    # but not as a new value: that would be a grant that never works.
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
        missing = [subject for subject in new_subjects if subject not in found]
        if missing:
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
                level=g.level,
            )
            for g in wanted
        ),
        key=lambda g: g.subject,
    )

    _store(session, resource, before, after, account_id=account_id, identity=identity, event="grants.replaced")
    session.commit()
    return after


def _store(
    session: Session,
    resource: Resource,
    before: list[SubjectGrant],
    after: list[SubjectGrant],
    *,
    account_id: str,
    identity: VerifiedIdentity,
    event: str,
) -> None:
    session.execute(
        sa.delete(ResourceGrant).where(
            ResourceGrant.subject_provider == ResourceGrant.STAFFOS_PROVIDER,
            ResourceGrant.tenant_id == resource.tenant_id,
            ResourceGrant.resource_type == resource.resource_type.value,
            ResourceGrant.resource_id == resource.id,
        )
    )
    for g in after:
        session.add(
            ResourceGrant(
                tenant_id=resource.tenant_id,
                resource_type=resource.resource_type.value,
                resource_id=resource.id,
                subject_type=g.subject_type,
                subject_id=g.subject_id,
                subject_name=g.subject_name[:255],
                include_descendants=g.include_descendants,
                level=g.level,
                expires_at=g.expires_at,
                created_by=account_id,
            )
        )
    session.add(
        ResourceGrantAudit(
            tenant_id=resource.tenant_id,
            resource_type=resource.resource_type.value,
            resource_id=resource.id,
            actor_account_id=account_id,
            actor_external_id=identity.external_user_id,
            event=event,
            detail=json.dumps(
                {"before": [g.to_dict() for g in before], "after": [g.to_dict() for g in after]},
                ensure_ascii=False,
            ),
        )
    )


# -- several resources at once --------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    """What became of one resource in a batch: changed (or already so), or why not."""

    resource_type: ResourceType
    resource_id: str
    ok: bool
    code: str = ""
    message: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "resource_type": self.resource_type.value,
            "resource_id": self.resource_id,
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
        }


def parse_subjects(payload: object) -> list[tuple[str, str]]:
    """A list of ``{subject_type, subject_id}``, validated for shape."""
    if payload is None:
        return []
    if not isinstance(payload, list) or len(payload) > MAX_SUBJECTS:
        raise GrantError(400, "invalid_grants", f"remove must be a list of at most {MAX_SUBJECTS} subjects")
    result: list[tuple[str, str]] = []
    for item in payload:
        if not isinstance(item, dict) or item.get("subject_type") not in (SubjectType.USER, SubjectType.ORG):
            raise GrantError(400, "invalid_grants", "each subject needs subject_type user or org")
        try:
            subject = (str(item["subject_type"]), identifier(item.get("subject_id")))
        except GatewayRejectedError:
            raise GrantError(400, "invalid_grants", "subject_id is malformed") from None
        if subject not in result:
            result.append(subject)
    return result


def change_many(
    session: Session,
    tenant_id: str,
    *,
    account_id: str,
    identity: VerifiedIdentity,
    credentials: GatewayCredentials,
    client: StaffOSGatewayClient,
    targets: list[tuple[ResourceType, str]],
    add: list[SubjectGrant],
    remove: list[tuple[str, str]],
) -> list[Outcome]:
    """Add ``add`` to (or update it on) every target, and take ``remove`` off them.

    Refused as a whole when the request is malformed or names somebody the grantor cannot see;
    otherwise each target succeeds or fails on its own -- one the grantor does not manage does
    not hold the others back.
    """
    if not targets or len(targets) > MAX_BATCH_RESOURCES:
        raise GrantError(400, "invalid_grants", f"name between 1 and {MAX_BATCH_RESOURCES} resources")
    if not add and not remove:
        raise GrantError(400, "invalid_grants", "nothing to add or remove")
    removing = set(remove)
    if any(g.subject in removing for g in add):
        raise GrantError(400, "invalid_grants", "a subject is both added and removed")
    now = naive_utc_now()
    if any(g.expires_at is not None and g.expires_at <= now for g in add):
        raise GrantError(400, "invalid_grants", "expires_at must be in the future")

    unique_targets = list(dict.fromkeys(targets))
    resources = {target: load_resource(session, tenant_id, *target) for target in unique_targets}

    # Names come from the grants already there; anybody new is looked up in portal-access as the
    # grantor, and the batch is refused if any of them is beyond what the grantor can see.
    known: dict[tuple[str, str], str] = {}
    for resource in resources.values():
        if resource is not None:
            known.update({g.subject: g.subject_name for g in current(session, resource)})
    new_subjects = [g.subject for g in add if g.subject not in known]
    if new_subjects:
        found = resolve_new_subjects(client, credentials, identity, new_subjects)
        if any(subject not in found for subject in new_subjects):
            raise GrantError(403, "subject_out_of_scope", "some people or organizations are outside what you can see")
        known.update({subject: found[subject].name for subject in new_subjects})

    outcomes: list[Outcome] = []
    for target in unique_targets:
        resource = resources[target]
        if resource is None:
            outcomes.append(Outcome(*target, ok=False, code="not_found", message="Resource not found."))
            continue
        if not can_manage(session, tenant_id, account_id, identity, resource.resource_type, resource.id):
            outcomes.append(
                Outcome(*target, ok=False, code="forbidden", message="Only its owners and administrators manage it.")
            )
            continue
        model = _MODELS[resource.resource_type]
        session.execute(sa.select(model.id).where(model.id == resource.id).with_for_update())
        before = current(session, resource)
        merged = {g.subject: g for g in before}
        for subject in removing:
            merged.pop(subject, None)
        for g in add:
            merged[g.subject] = dataclasses.replace(g, subject_name=known[g.subject])
        after = sorted(merged.values(), key=lambda g: g.subject)
        if after != before:
            _store(session, resource, before, after, account_id=account_id, identity=identity, event="grants.batch")
        session.commit()
        outcomes.append(Outcome(*target, ok=True))
    return outcomes
