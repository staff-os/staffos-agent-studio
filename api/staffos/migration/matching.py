"""Which resource in this workspace a packaged resource corresponds to, and what may be done about it.

A packaged resource can meet this workspace in three ways, tried in this order:

``lineage``
    The same object, by identity rather than by id: an earlier import recorded that this source
    resource became that target resource (``MigrationResourceMap``), or that some resource with
    the same *origin* did -- the workspace it was first created in and its id there, which
    packages carry from hop to hop (``package.ResourceOrigin``). A resource coming back to its own
    origin workspace is matched to itself. The strongest signal: it survives renames on either
    side, fresh ids on import, ids that could not be kept because they were taken, and packages
    that travelled A -> B -> C.
``id``
    A resource here has the same id. Imports keep source ids wherever the id is free, so this is
    what a second import of a resource looks like when the first one predates the lineage map, or
    when a package travels back to the environment the resource originally came from. For a
    package exported from this very workspace the id is tried *first*: it names the resource here
    directly, and the original must win over a copy that an earlier import made of it.
``name``
    Only the name is shared. Weaker by nature -- two teams can each have built a "客服助手" -- so a
    name match is reported as a *conflict* rather than as the same resource, and the suggested
    strategy is more cautious for it.
``provider``
    Tool and model credentials only: no credential here is this one, but the tool is already
    authorised with another, or the model already configured with one. Reusing that one is what
    the runtime would do anyway.

Two resource types have an identity of their own besides the id. An MCP server is the same server
when its server identifier is -- that is what every node calling it names -- or when it has the
same URL (by hash; the URL itself may not travel). A tool credential is the same credential when
the provider and the credential's name are; a model credential when the provider (and, for a
custom model, the model) and the credential's name are.

What can be done with a match is the strategy:

=============  =============================================================================
``create``     nothing matched: create it, keeping the source id when it is free
``overwrite``  update the matched resource in place. Its id, its access settings, API keys, site
               and logs all stay; what changes is its configuration. Backed up first.
``copy``       create a new one alongside, renamed where names must be unique. A copy of something
               already here (a lineage or id match) is a new object: it is not recorded as the
               counterpart, so the next import of the same package still finds the original.
``skip``       leave this workspace as it is. References from other imported resources then point
               at the matched resource, which is the right outcome for a shared dependency such as
               a skill that already exists here.
``auto``       workflow tools only: they follow the app they run (see ``importer``).
=============  =============================================================================
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from models.agent import Agent, AgentScope, AgentStatus
from models.dataset import Dataset
from models.model import App, AppMode
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential, ProviderType
from models.skill import Skill
from models.tools import ApiToolProvider, BuiltinToolProvider, MCPToolProvider, WorkflowToolProvider

from .catalog import is_uuid, model_provider_aliases, model_type_literals, model_type_of, provider_aliases
from .models import MigrationResourceMap
from .package import PackageResource, ResourceOrigin, ResourceType

CREATE = "create"
OVERWRITE = "overwrite"
COPY = "copy"
SKIP = "skip"
AUTO = "auto"


@dataclass
class Match:
    by: str
    target_id: str
    target_name: str
    updated_at: int | None = None
    #: Set when the matched resource cannot take this one's configuration -- an app of another
    #: mode, say. Overwriting is then not offered.
    incompatible: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "by": self.by,
            "target_id": self.target_id,
            "target_name": self.target_name,
            "updated_at": self.updated_at,
            "incompatible": self.incompatible,
        }


def _ts(value: Any) -> int | None:
    return int(value.timestamp()) if value is not None else None


class Matcher:
    def __init__(self, session: Session, *, tenant_id: str, source_tenant_id: str) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._source_tenant_id = source_tenant_id

    def lineage(self, resource_type: ResourceType, source_id: str) -> str | None:
        return self._session.scalar(
            select(MigrationResourceMap.target_id).where(
                MigrationResourceMap.tenant_id == self._tenant_id,
                MigrationResourceMap.resource_type == resource_type.value,
                MigrationResourceMap.source_tenant_id == self._source_tenant_id,
                MigrationResourceMap.source_id == source_id,
            )
        )

    def origin(self, resource: PackageResource) -> ResourceOrigin:
        """Where the resource was first created; a package without origins was its own origin."""
        return resource.origin or ResourceOrigin(tenant_id=self._source_tenant_id, id=resource.id)

    def identity_targets(self, resource: PackageResource) -> list[str]:
        """Ids of resources here known to be this very object, strongest evidence first."""
        found: list[str] = []

        def add(target_id: str | None) -> None:
            if target_id and target_id not in found:
                found.append(target_id)

        add(self.lineage(resource.type, resource.id))
        origin = self.origin(resource)
        if origin.tenant_id == self._tenant_id:
            # Back where it was created: the original is the object itself.
            add(origin.id)
        rows = self._session.scalars(
            select(MigrationResourceMap.target_id)
            .where(
                MigrationResourceMap.tenant_id == self._tenant_id,
                MigrationResourceMap.resource_type == resource.type.value,
                or_(
                    and_(
                        MigrationResourceMap.origin_tenant_id == origin.tenant_id,
                        MigrationResourceMap.origin_id == origin.id,
                    ),
                    and_(
                        MigrationResourceMap.source_tenant_id == origin.tenant_id,
                        MigrationResourceMap.source_id == origin.id,
                    ),
                ),
            )
            .order_by(MigrationResourceMap.updated_at.desc())
        )
        for target_id in rows:
            add(target_id)
        return found

    def identity_attempts(self, resource: PackageResource) -> list[tuple[str, str]]:
        """``(by, target id)`` pairs to try in order before falling back to the name.

        A package exported from this very workspace names its resources here directly, so its own
        ids come first: the original wins over any copy that an earlier import made of it.
        """
        lineage = [("lineage", target) for target in self.identity_targets(resource)]
        if self._source_tenant_id == self._tenant_id:
            return [("id", resource.id), *lineage]
        return [*lineage, ("id", resource.id)]

    def match(self, resource: PackageResource) -> Match | None:
        finder = {
            ResourceType.APP: self._match_app,
            ResourceType.AGENT: self._match_agent,
            ResourceType.SKILL: self._match_skill,
            ResourceType.WORKFLOW_TOOL: self._match_workflow_tool,
            ResourceType.API_TOOL: self._match_api_tool,
            ResourceType.MCP: self._match_mcp,
            ResourceType.TOOL_CREDENTIAL: self._match_tool_credential,
            ResourceType.MODEL_CREDENTIAL: self._match_model_credential,
            ResourceType.DATASET: self._match_dataset,
        }[resource.type]
        return finder(resource)

    # -- per type ---------------------------------------------------------------------------------

    def _app(self, app_id: str) -> App | None:
        return self._session.scalar(
            select(App).where(
                App.id == app_id, App.tenant_id == self._tenant_id, App.status == "normal", App.mode != AppMode.AGENT
            )
        )

    def _match_app(self, resource: PackageResource) -> Match | None:
        mode = resource.meta.get("mode")
        candidates: list[tuple[str, App | None]] = [
            (by, self._app(target)) for by, target in self.identity_attempts(resource)
        ]
        for by, app in candidates:
            if app is not None:
                return self._app_match(by, app, mode)
        app = self._session.scalar(
            select(App)
            .where(
                App.tenant_id == self._tenant_id,
                App.status == "normal",
                App.mode != AppMode.AGENT,
                App.name == resource.name,
            )
            .order_by((App.mode == mode).desc(), App.updated_at.desc())
            .limit(1)
        )
        return self._app_match("name", app, mode) if app is not None else None

    @staticmethod
    def _app_match(by: str, app: App, mode: str | None) -> Match:
        app_mode = getattr(app.mode, "value", app.mode)
        return Match(
            by=by,
            target_id=app.id,
            target_name=app.name,
            updated_at=_ts(app.updated_at),
            incompatible=None if app_mode == mode else f"目标应用类型为 {app_mode}，与包内的 {mode} 不同",
        )

    def _agent(self, **criteria: Any) -> Agent | None:
        clauses = [getattr(Agent, name) == value for name, value in criteria.items()]
        return self._session.scalar(
            select(Agent)
            .where(
                Agent.tenant_id == self._tenant_id,
                Agent.scope == AgentScope.ROSTER,
                Agent.status == AgentStatus.ACTIVE,
                Agent.app_id.is_not(None),
                *clauses,
            )
            .limit(1)
        )

    def _match_agent(self, resource: PackageResource) -> Match | None:
        attempts: list[tuple[str, dict[str, Any]]] = [
            (by, {"id": target}) for by, target in self.identity_attempts(resource)
        ]
        if resource.meta.get("app_id"):
            # The app id is what an import keeps, the agent id is allocated fresh -- so an agent
            # imported before the lineage map existed is found through its app.
            attempts.append(("id", {"app_id": resource.meta["app_id"]}))
        attempts.append(("name", {"name": resource.name}))
        for by, criteria in attempts:
            agent = self._agent(**criteria)
            if agent is not None:
                return Match(by=by, target_id=agent.id, target_name=agent.name, updated_at=_ts(agent.updated_at))
        return None

    def _match_skill(self, resource: PackageResource) -> Match | None:
        def find(**criteria: Any) -> Skill | None:
            clauses = [getattr(Skill, name) == value for name, value in criteria.items()]
            return self._session.scalar(select(Skill).where(Skill.tenant_id == self._tenant_id, *clauses).limit(1))

        attempts: list[tuple[str, dict[str, Any]]] = [
            (by, {"id": target}) for by, target in self.identity_attempts(resource)
        ]
        attempts.append(("name", {"name": resource.meta.get("name") or resource.name}))
        for by, criteria in attempts:
            skill = find(**criteria)
            if skill is not None:
                return Match(
                    by=by,
                    target_id=skill.id,
                    target_name=skill.display_name or skill.name,
                    updated_at=_ts(skill.updated_at),
                )
        return None

    def _match_workflow_tool(self, resource: PackageResource) -> Match | None:
        def find(**criteria: Any) -> WorkflowToolProvider | None:
            clauses = [getattr(WorkflowToolProvider, name) == value for name, value in criteria.items()]
            return self._session.scalar(
                select(WorkflowToolProvider).where(WorkflowToolProvider.tenant_id == self._tenant_id, *clauses).limit(1)
            )

        attempts: list[tuple[str, dict[str, Any]]] = [
            (by, {"id": target}) for by, target in self.identity_attempts(resource)
        ]
        attempts.append(("name", {"name": resource.meta.get("tool_name") or resource.name}))
        for by, criteria in attempts:
            provider = find(**criteria)
            if provider is not None:
                return Match(
                    by=by,
                    target_id=provider.id,
                    target_name=provider.label or provider.name,
                    updated_at=_ts(provider.updated_at),
                )
        return None

    def _match_api_tool(self, resource: PackageResource) -> Match | None:
        def find(**criteria: Any) -> ApiToolProvider | None:
            clauses = [getattr(ApiToolProvider, name) == value for name, value in criteria.items()]
            return self._session.scalar(
                select(ApiToolProvider).where(ApiToolProvider.tenant_id == self._tenant_id, *clauses).limit(1)
            )

        attempts: list[tuple[str, dict[str, Any]]] = [
            (by, {"id": target}) for by, target in self.identity_attempts(resource)
        ]
        attempts.append(("name", {"name": resource.meta.get("provider_name") or resource.name}))
        for by, criteria in attempts:
            provider = find(**criteria)
            if provider is not None:
                return Match(
                    by=by, target_id=provider.id, target_name=provider.name, updated_at=_ts(provider.updated_at)
                )
        return None

    def _match_mcp(self, resource: PackageResource) -> Match | None:
        def find(**criteria: Any) -> MCPToolProvider | None:
            if "id" in criteria and not is_uuid(str(criteria["id"])):
                return None
            clauses = [getattr(MCPToolProvider, name) == value for name, value in criteria.items()]
            return self._session.scalar(
                select(MCPToolProvider).where(MCPToolProvider.tenant_id == self._tenant_id, *clauses).limit(1)
            )

        attempts: list[tuple[str, dict[str, Any]]] = [
            (by, {"id": target}) for by, target in self.identity_attempts(resource)
        ]
        if resource.meta.get("server_identifier"):
            attempts.append(("id", {"server_identifier": resource.meta["server_identifier"]}))
        if resource.meta.get("server_url_hash"):
            attempts.append(("id", {"server_url_hash": resource.meta["server_url_hash"]}))
        attempts.append(("name", {"name": resource.meta.get("name") or resource.name}))
        for by, criteria in attempts:
            provider = find(**criteria)
            if provider is not None:
                return Match(
                    by=by, target_id=provider.id, target_name=provider.name, updated_at=_ts(provider.updated_at)
                )
        return None

    def _match_tool_credential(self, resource: PackageResource) -> Match | None:
        provider = str(resource.meta.get("provider") or "")
        aliases = provider_aliases(provider) if provider else []

        def find(by: str, *clauses: Any) -> Match | None:
            row = self._session.scalar(
                select(BuiltinToolProvider)
                .where(BuiltinToolProvider.tenant_id == self._tenant_id, *clauses)
                .order_by(BuiltinToolProvider.is_default.desc(), BuiltinToolProvider.created_at.asc())
                .limit(1)
            )
            if row is None:
                return None
            return Match(by=by, target_id=row.id, target_name=row.name, updated_at=_ts(row.updated_at))

        for by, target in self.identity_attempts(resource):
            if is_uuid(target) and (found := find(by, BuiltinToolProvider.id == target)) is not None:
                return found
        if not aliases:
            return None
        return find(
            "name",
            BuiltinToolProvider.provider.in_(aliases),
            BuiltinToolProvider.name == resource.meta.get("credential_name"),
        ) or find("provider", BuiltinToolProvider.provider.in_(aliases))

    def _match_dataset(self, resource: PackageResource) -> Match | None:
        for by, target in self.identity_attempts(resource):
            if not is_uuid(target):
                continue
            row = self._session.scalar(
                select(Dataset).where(Dataset.tenant_id == self._tenant_id, Dataset.id == target)
            )
            if row is not None:
                return Match(by=by, target_id=row.id, target_name=row.name, updated_at=_ts(row.updated_at))
        row = self._session.scalar(
            select(Dataset)
            .where(Dataset.tenant_id == self._tenant_id, Dataset.name == (resource.meta.get("name") or resource.name))
            .limit(1)
        )
        if row is None:
            return None
        return Match(by="name", target_id=row.id, target_name=row.name, updated_at=_ts(row.updated_at))

    def _match_model_credential(self, resource: PackageResource) -> Match | None:
        meta = resource.meta
        provider = str(meta.get("provider") or "")
        aliases = model_provider_aliases(provider) if provider else []
        name = meta.get("credential_name")
        if meta.get("scope") == "model":
            return self._match_custom_model_credential(resource, aliases, name)

        for by, target in self.identity_attempts(resource):
            if not is_uuid(target):
                continue
            row = self._session.scalar(
                select(ProviderCredential).where(
                    ProviderCredential.tenant_id == self._tenant_id, ProviderCredential.id == target
                )
            )
            if row is not None:
                return Match(by=by, target_id=row.id, target_name=row.credential_name, updated_at=_ts(row.updated_at))
        if not aliases:
            return None
        row = self._session.scalar(
            select(ProviderCredential)
            .where(
                ProviderCredential.tenant_id == self._tenant_id,
                ProviderCredential.provider_name.in_(aliases),
                ProviderCredential.credential_name == name,
            )
            .limit(1)
        )
        if row is not None:
            return Match(by="name", target_id=row.id, target_name=row.credential_name, updated_at=_ts(row.updated_at))
        # The provider is configured here already: its current credential is what models run with.
        current = self._session.scalar(
            select(ProviderCredential)
            .join(Provider, Provider.credential_id == ProviderCredential.id)
            .where(
                Provider.tenant_id == self._tenant_id,
                Provider.provider_name.in_(aliases),
                Provider.provider_type == ProviderType.CUSTOM,
            )
            .limit(1)
        )
        if current is None:
            return None
        return Match(
            by="provider", target_id=current.id, target_name=current.credential_name, updated_at=_ts(current.updated_at)
        )

    def _match_custom_model_credential(self, resource: PackageResource, aliases: list[str], name: Any) -> Match | None:
        meta = resource.meta
        for by, target in self.identity_attempts(resource):
            if not is_uuid(target):
                continue
            row = self._session.scalar(
                select(ProviderModelCredential).where(
                    ProviderModelCredential.tenant_id == self._tenant_id, ProviderModelCredential.id == target
                )
            )
            if row is not None:
                return Match(by=by, target_id=row.id, target_name=row.credential_name, updated_at=_ts(row.updated_at))
        kind = model_type_of(str(meta.get("model_type") or ""))
        if not aliases or kind is None:
            return None
        same_model = (
            ProviderModelCredential.tenant_id == self._tenant_id,
            ProviderModelCredential.provider_name.in_(aliases),
            ProviderModelCredential.model_name == meta.get("model"),
            ProviderModelCredential.model_type.in_(model_type_literals(kind)),
        )
        row = self._session.scalar(
            select(ProviderModelCredential).where(*same_model, ProviderModelCredential.credential_name == name).limit(1)
        )
        if row is not None:
            return Match(by="name", target_id=row.id, target_name=row.credential_name, updated_at=_ts(row.updated_at))
        current = self._session.scalar(
            select(ProviderModelCredential)
            .join(ProviderModel, ProviderModel.credential_id == ProviderModelCredential.id)
            .where(*same_model, ProviderModel.tenant_id == self._tenant_id)
            .limit(1)
        )
        if current is None:
            return None
        return Match(
            by="provider", target_id=current.id, target_name=current.credential_name, updated_at=_ts(current.updated_at)
        )


def _carries_values(resource: PackageResource) -> bool:
    return bool(resource.meta.get("credentials_included")) and resource.path is not None


def allowed_strategies(resource: PackageResource, match: Match | None) -> list[str]:
    if resource.type == ResourceType.WORKFLOW_TOOL:
        return [AUTO]
    if resource.type == ResourceType.TOOL_CREDENTIAL:
        # Without its values a credential cannot be created or updated here, only reused.
        if not _carries_values(resource):
            return [SKIP]
        if match is None:
            return [CREATE, SKIP]
        # Another credential of the same tool: reuse it, or add this one next to it.
        return [SKIP, COPY] if match.by == "provider" else [SKIP, OVERWRITE]
    if resource.type == ResourceType.DATASET:
        # A knowledge base is never overwritten: its documents and chunks are people's work here.
        return [CREATE, SKIP] if match is None else [SKIP, COPY]
    if resource.type == ResourceType.MODEL_CREDENTIAL:
        # Secrets the package lacks can be typed in at import, so even a keyless one can be created.
        if match is None:
            return [CREATE, SKIP]
        return [SKIP, COPY] if match.by == "provider" else [SKIP, OVERWRITE]
    if match is None:
        return [CREATE, SKIP]
    if resource.type == ResourceType.API_TOOL:
        # Tool names are the tool's identity in every node that calls it, so a renamed copy would
        # be one nothing calls. Reuse it or update it.
        return [SKIP, OVERWRITE]
    if resource.type == ResourceType.MCP:
        # Nodes call an MCP server by its identifier, which is unique here: the same server cannot
        # be added twice. One that only shares the name can be, under another name.
        return [SKIP, OVERWRITE] if match.by in ("lineage", "id") else [SKIP, COPY, OVERWRITE]
    allowed = [OVERWRITE, COPY, SKIP]
    if match.incompatible:
        allowed.remove(OVERWRITE)
    return allowed


def suggested_strategy(resource: PackageResource, match: Match | None) -> str:
    """The default the console pre-selects.

    The same resource coming back (lineage or id) is updated. A name-only match is treated as a
    *different* resource that happens to share a name, unless names are the resource's identity:
    skills and agents are unique by name in a workspace, so a selected skill or agent with a taken
    name is most likely the same thing, and an unselected one -- a dependency -- is reused.
    """
    allowed = allowed_strategies(resource, match)
    if resource.type == ResourceType.WORKFLOW_TOOL or match is None:
        # A workflow tool's name match is meaningless on its own -- it may run some other app
        # entirely -- so whatever it matched, it follows its app.
        return allowed[0]
    if resource.type in (
        ResourceType.API_TOOL,
        ResourceType.MCP,
        ResourceType.TOOL_CREDENTIAL,
        ResourceType.MODEL_CREDENTIAL,
        ResourceType.DATASET,
    ):
        # Endpoints and keys are what makes each environment the environment it is: one this
        # workspace already has is the one to keep using, unless somebody asks otherwise.
        return SKIP
    if match.by in ("lineage", "id"):
        return OVERWRITE if OVERWRITE in allowed else COPY
    if not resource.selected:
        return SKIP
    if resource.type in (ResourceType.SKILL, ResourceType.AGENT) and OVERWRITE in allowed:
        return OVERWRITE
    return COPY
