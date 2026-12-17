"""What this workspace has to export, and what each resource drags along with it.

Two questions, answered from the database rather than from rendered DSL:

* ``list_tree`` -- every app, agent and skill, grouped by type, for the tree on the export tab;
* ``resolve`` -- given a selection, the full set of resources an export must contain for the
  selection to work somewhere else, each with the edges that pulled it in.

Reading the database instead of exporting and parsing is what keeps the second question cheap
enough to answer on every click: an upstream DSL export asks the plugin daemon about every
dependency, and the console re-resolves each time the selection changes.

It must read *the same state the exporter will write*, or the preview would promise one closure
and the package would contain another. Hence the ``version`` argument, which picks the published
workflow / active agent snapshot / latest skill version exactly as ``exporter`` does.

The edges, per type:

=================  ===================================================================
app (workflow)     tool nodes and Agent (strategy) node tools on workflow, API or MCP
                   tools; agent nodes' workspace skills, tools and knowledge bases
                   (through each node's bound agent snapshot)
app (chat-like)    ``agent_mode.tools`` and ``dataset_configs`` of its model config
agent              its workspace skills, and the tools and knowledge in its Soul
workflow tool      the workflow app it runs
any of the above   the credential each builtin / plugin tool it calls runs with: the
                   one a reference pins, else the provider's default -- the one the
                   runtime picks (``ToolManager.get_tool_runtime``); and the credential
                   each model it selects runs with: the custom model's current one, else
                   the provider's (``ProviderConfiguration.get_current_credentials``)
skill, API tool,   nothing
MCP, credentials
=================  ===================================================================

Knowledge bases are external references matched by name, unless the export includes them
(``include_datasets``): then each one an app or agent uses -- a workspace-built one whose documents
are uploaded files -- is a resource of its own, depending on the credentials of its embedding and
rerank models. Its documents are re-uploaded and re-indexed on import. MCP servers always travel: a
fresh environment has none, and every node calling one fails without it.
"""

from __future__ import annotations

import json
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import String, literal, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import BindParameter

from core.agent.publish_visibility import agent_has_workflow_callable_active_snapshot
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import (
    Agent,
    AgentConfigDraft,
    AgentConfigDraftType,
    AgentConfigSnapshot,
    AgentScope,
    AgentStatus,
    WorkflowAgentNodeBinding,
)
from models.dataset import Dataset, Document
from models.model import App, AppMode, AppModelConfig
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential, ProviderType
from models.provider_ids import ModelProviderID, ToolProviderID
from models.skill import AgentSkillBinding, AgentSkillBindingSnapshot, Skill
from models.tools import ApiToolProvider, BuiltinToolProvider, MCPToolProvider, WorkflowToolProvider
from models.workflow import Workflow

from . import refs as refs_module
from .package import ExportVersion, ResourceType, resource_key, split_key

WORKFLOW_MODES = (AppMode.WORKFLOW, AppMode.ADVANCED_CHAT)


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except (TypeError, ValueError, AttributeError):
        return False
    return True


def provider_aliases(provider: str) -> list[str]:
    """Every ``tool_builtin_providers.provider`` value a tool reference to ``provider`` can match.

    The runtime looks a plugin tool's credential up by the full id or by the bare provider name
    (``ToolManager.get_tool_runtime``); older rows hold either.
    """
    aliases = [provider]
    try:
        parsed = ToolProviderID(provider)
    except Exception:
        return aliases
    for alias in (str(parsed), parsed.provider_name):
        if alias and alias not in aliases:
            aliases.append(alias)
    return aliases


def provider_short_name(provider: str) -> str:
    try:
        return ToolProviderID(provider).provider_name or provider
    except Exception:
        return provider


def model_provider_aliases(provider: str) -> list[str]:
    """Every ``provider_name`` a model provider is stored under.

    The full id, and for langgenius providers the bare name too
    (``ProviderConfiguration._get_provider_names``).
    """
    aliases = [provider]
    try:
        parsed = ModelProviderID(provider)
    except Exception:
        return aliases
    candidates = [str(parsed)]
    if parsed.is_langgenius():
        candidates.append(parsed.provider_name)
    for alias in candidates:
        if alias and alias not in aliases:
            aliases.append(alias)
    return aliases


def model_provider_label(provider: str) -> str:
    try:
        return ModelProviderID(provider).provider_name or provider
    except Exception:
        return provider


_MODEL_TYPES_BY_ORIGIN = {model_type.to_origin_model_type(): model_type for model_type in ModelType}


def model_type_of(value: str) -> ModelType | None:
    """A model type as documents spell it: canonical (``llm``) or provider-native (``text-generation``)."""
    try:
        return ModelType(value)
    except ValueError:
        return _MODEL_TYPES_BY_ORIGIN.get(value)


def model_type_literals(model_type: ModelType) -> tuple[BindParameter[str], ...]:
    """Both spellings a row may hold, as plain string literals.

    ``EnumText`` refuses the legacy spelling when binding, as in
    ``provider_configuration._model_type_db_literals``.
    """
    values = dict.fromkeys((model_type.value, model_type.to_origin_model_type()))
    return tuple(literal(value, type_=String) for value in values)


ModelCredentialRow = ProviderCredential | ProviderModelCredential


def find_model_credential(
    session: Session, *, tenant_id: str, provider: str, model: str, model_type: str
) -> ModelCredentialRow | None:
    """The credential a model runs with: its custom model's current one, else its provider's.

    The order ``ProviderConfiguration.get_current_credentials`` reads them in, for a provider the
    workspace configured itself rather than one the system hosts.
    """
    aliases = model_provider_aliases(provider)
    kind = model_type_of(model_type)
    if kind is not None:
        custom = session.scalar(
            select(ProviderModel).where(
                ProviderModel.tenant_id == tenant_id,
                ProviderModel.provider_name.in_(aliases),
                ProviderModel.model_name == model,
                ProviderModel.model_type.in_(model_type_literals(kind)),
                ProviderModel.credential_id.is_not(None),
            )
        )
        if custom is not None:
            row = session.scalar(
                select(ProviderModelCredential).where(
                    ProviderModelCredential.tenant_id == tenant_id,
                    ProviderModelCredential.id == custom.credential_id,
                )
            )
            if row is not None:
                return row
    record = session.scalar(
        select(Provider).where(
            Provider.tenant_id == tenant_id,
            Provider.provider_name.in_(aliases),
            Provider.provider_type == ProviderType.CUSTOM,
            Provider.credential_id.is_not(None),
        )
    )
    if record is None:
        return None
    return session.scalar(
        select(ProviderCredential).where(
            ProviderCredential.tenant_id == tenant_id, ProviderCredential.id == record.credential_id
        )
    )


def find_tool_credential(
    session: Session, *, tenant_id: str, provider: str, credential_id: str | None
) -> BuiltinToolProvider | None:
    """The credential a tool reference runs with: the one it pins, or the provider's default."""
    if credential_id:
        if not is_uuid(credential_id):
            return None
        return session.scalar(
            select(BuiltinToolProvider).where(
                BuiltinToolProvider.tenant_id == tenant_id, BuiltinToolProvider.id == credential_id
            )
        )
    return session.scalar(
        select(BuiltinToolProvider)
        .where(BuiltinToolProvider.tenant_id == tenant_id, BuiltinToolProvider.provider.in_(provider_aliases(provider)))
        .order_by(BuiltinToolProvider.is_default.desc(), BuiltinToolProvider.created_at.asc())
        .limit(1)
    )


def find_mcp_provider(session: Session, *, tenant_id: str, reference: str) -> MCPToolProvider | None:
    """The MCP server a persisted reference names: a row id in older documents, else a server identifier.

    The same order as ``MCPToolManageService.get_provider_by_persisted_reference``, which is what
    the runtime resolves with -- a server identifier is free text and may itself look like a uuid.
    """
    provider = None
    if is_uuid(reference):
        provider = session.scalar(
            select(MCPToolProvider).where(MCPToolProvider.tenant_id == tenant_id, MCPToolProvider.id == reference)
        )
    if provider is None:
        provider = session.scalar(
            select(MCPToolProvider).where(
                MCPToolProvider.tenant_id == tenant_id, MCPToolProvider.server_identifier == reference
            )
        )
    return provider


@dataclass
class SourceNode:
    key: str
    type: ResourceType
    id: str
    name: str
    published: bool = False
    depends_on: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    #: Agent Souls this resource exports, as plain dicts. Their ``config_skills`` and
    #: ``config_files`` are what the exporter copies into ``files/``.
    souls: list[dict[str, Any]] = field(default_factory=list)
    #: A workflow app's Souls by the agent node that runs them, so the exporter can tell which
    #: package of the DSL each one became (``agent_wiring``).
    node_souls: dict[str, dict[str, Any]] = field(default_factory=dict)
    datasets: dict[str, str] = field(default_factory=dict)
    mcp_providers: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "type": self.type.value,
            "id": self.id,
            "name": self.name,
            "published": self.published,
            "depends_on": self.depends_on,
            "meta": self.meta,
            "warnings": self.warnings,
        }


@dataclass
class Resolution:
    nodes: dict[str, SourceNode]
    selected: list[str]
    #: Dependency keys that point at something no longer there, with who pointed at them.
    missing: dict[str, list[str]]
    datasets: dict[str, dict[str, Any]]
    mcp_providers: dict[str, dict[str, Any]]

    def required_by(self) -> dict[str, list[str]]:
        reverse: dict[str, list[str]] = {}
        for node in self.nodes.values():
            for dependency in node.depends_on:
                reverse.setdefault(dependency, []).append(node.key)
        return reverse

    def to_dict(self) -> dict[str, Any]:
        reverse = self.required_by()
        return {
            "selected": self.selected,
            "resources": [
                {**node.summary(), "selected": key in self.selected, "required_by": reverse.get(key, [])}
                for key, node in self.nodes.items()
            ],
            "missing": [{"key": key, "referenced_by": by} for key, by in self.missing.items()],
            "datasets": list(self.datasets.values()),
            "mcp_providers": list(self.mcp_providers.values()),
        }


def _icon(app: App) -> dict[str, Any]:
    icon_type = getattr(app.icon_type, "value", app.icon_type)
    return {"icon_type": icon_type, "icon": app.icon, "icon_background": app.icon_background}


def _timestamp(value: Any) -> int | None:
    return int(value.timestamp()) if value is not None else None


class SourceCatalog:
    def __init__(
        self,
        session: Session,
        *,
        tenant_id: str,
        version: ExportVersion = ExportVersion.PUBLISHED,
        include_datasets: bool = False,
    ) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._version = version
        self._include_datasets = include_datasets
        self._cache: dict[str, SourceNode | None] = {}
        self._selected: set[str] = set()
        self._workflow_versions: dict[str, Workflow] = {}
        self._workflow_sources: dict[str, str] = {}

    # -- the tree ---------------------------------------------------------------------------------

    def list_tree(self) -> dict[str, list[dict[str, Any]]]:
        apps = self._session.scalars(
            select(App)
            .where(
                App.tenant_id == self._tenant_id,
                App.status == "normal",
                App.is_universal.is_(False),
                App.mode != AppMode.AGENT,
            )
            .order_by(App.updated_at.desc())
        ).all()
        agents = self._session.execute(
            select(Agent, App)
            .join(App, App.id == Agent.app_id)
            .where(
                Agent.tenant_id == self._tenant_id,
                Agent.scope == AgentScope.ROSTER,
                Agent.status == AgentStatus.ACTIVE,
                App.status == "normal",
            )
            .order_by(Agent.updated_at.desc())
        ).all()
        skills = self._session.scalars(
            select(Skill).where(Skill.tenant_id == self._tenant_id).order_by(Skill.updated_at.desc())
        ).all()
        return {
            "apps": [
                {
                    "key": resource_key(ResourceType.APP, app.id),
                    "id": app.id,
                    "name": app.name,
                    "mode": getattr(app.mode, "value", app.mode),
                    "description": app.description or "",
                    "published": app.workflow_id is not None if app.mode in WORKFLOW_MODES else True,
                    "updated_at": _timestamp(app.updated_at),
                    **_icon(app),
                }
                for app in apps
            ],
            "agents": [
                {
                    "key": resource_key(ResourceType.AGENT, agent.id),
                    "id": agent.id,
                    "app_id": app.id,
                    "name": agent.name,
                    "description": agent.description or "",
                    "role": agent.role or "",
                    "published": agent_has_workflow_callable_active_snapshot(session=self._session, agent=agent),
                    "updated_at": _timestamp(agent.updated_at),
                    "icon_type": getattr(agent.icon_type, "value", agent.icon_type),
                    "icon": agent.icon,
                    "icon_background": agent.icon_background,
                }
                for agent, app in agents
            ],
            "skills": [
                {
                    "key": resource_key(ResourceType.SKILL, skill.id),
                    "id": skill.id,
                    "name": skill.display_name or skill.name,
                    "skill_name": skill.name,
                    "description": skill.description or "",
                    "icon": skill.icon,
                    "published": skill.latest_published_version_id is not None,
                    "updated_at": _timestamp(skill.updated_at),
                }
                for skill in skills
            ],
        }

    # -- the closure ------------------------------------------------------------------------------

    def resolve(self, selected: Iterable[str]) -> Resolution:
        selected_keys = list(dict.fromkeys(selected))
        # 同一目录可能先列资源再预览；每次解析都重新确定本次选择与工具锁定的版本。
        self._selected = set(selected_keys)
        self._cache.clear()
        self._workflow_versions.clear()
        self._workflow_sources.clear()
        nodes: dict[str, SourceNode] = {}
        missing: dict[str, list[str]] = {}
        datasets: dict[str, dict[str, Any]] = {}
        mcp_providers: dict[str, dict[str, Any]] = {}
        queue: deque[tuple[str, str | None]] = deque((key, None) for key in selected_keys)
        while queue:
            key, referenced_by = queue.popleft()
            if key in nodes:
                continue
            node = self.node(key)
            if node is None:
                missing.setdefault(key, [])
                if referenced_by:
                    missing[key].append(referenced_by)
                continue
            nodes[key] = node
            for dataset_id, name in node.datasets.items():
                entry = datasets.setdefault(dataset_id, {"id": dataset_id, "name": name, "referenced_by": []})
                entry["name"] = entry["name"] or name
                entry["referenced_by"].append(key)
            for provider_id, name in node.mcp_providers.items():
                entry = mcp_providers.setdefault(provider_id, {"id": provider_id, "name": name, "referenced_by": []})
                entry["referenced_by"].append(key)
            for dependency in node.depends_on:
                if dependency not in nodes:
                    queue.append((dependency, key))
        if datasets:
            # Graph nodes name knowledge bases by id alone; the name is what the target matches on.
            for dataset_id, name in self._session.execute(
                select(Dataset.id, Dataset.name).where(
                    Dataset.tenant_id == self._tenant_id, Dataset.id.in_(list(datasets))
                )
            ).all():
                datasets[dataset_id]["name"] = name
        return Resolution(
            nodes=nodes,
            selected=[key for key in selected_keys if key in nodes],
            missing=missing,
            datasets=datasets,
            mcp_providers=mcp_providers,
        )

    def node(self, key: str) -> SourceNode | None:
        if key not in self._cache:
            try:
                resource_type, resource_id = split_key(key)
            except ValueError:
                self._cache[key] = None
                return None
            loader = {
                ResourceType.APP: self._app_node,
                ResourceType.AGENT: self._agent_node,
                ResourceType.SKILL: self._skill_node,
                ResourceType.WORKFLOW_TOOL: self._workflow_tool_node,
                ResourceType.API_TOOL: self._api_tool_node,
                ResourceType.MCP: self._mcp_node,
                ResourceType.TOOL_CREDENTIAL: self._tool_credential_node,
                ResourceType.MODEL_CREDENTIAL: self._model_credential_node,
                ResourceType.DATASET: self._dataset_node,
            }[resource_type]
            self._cache[key] = loader(resource_id)
        return self._cache[key]

    # -- per type ---------------------------------------------------------------------------------

    def _app_node(self, app_id: str) -> SourceNode | None:
        source_id = self._workflow_sources.get(app_id, app_id)
        app = self._session.scalar(
            select(App).where(App.id == source_id, App.tenant_id == self._tenant_id, App.status == "normal")
        )
        if app is None or app.mode == AppMode.AGENT:
            return None
        node = SourceNode(
            key=resource_key(ResourceType.APP, app_id),
            type=ResourceType.APP,
            id=app_id,
            name=app.name,
            meta={"mode": getattr(app.mode, "value", app.mode), "description": app.description or "", **_icon(app)},
        )
        if app.mode in WORKFLOW_MODES:
            node.published = app.workflow_id is not None
            workflow = self._workflow_versions.get(app_id) or self._export_workflow(app)
            if workflow is None:
                node.warnings.append("应用没有可导出的工作流")
                return node
            node.meta["workflow_id"] = workflow.id
            node.meta["exports_published"] = workflow.version != Workflow.VERSION_DRAFT
            if app_id in self._workflow_versions:
                node.published = True
                node.meta["workflow_tool_version"] = workflow.version
            if source_id != app_id:
                # 用户选择的应用状态与工具运行版本不同，分别保留，不能静默替换其中一个。
                node.name = f"{app.name}（工具版本 {workflow.version}）"
                node.meta["source_app_id"] = source_id
                node.warnings.append("所选应用与工具绑定版本不同，工具使用单独的版本副本")
            document_refs = refs_module.collect(workflow.graph_dict)
            skill_ids: list[str] = []
            bindings = self._session.scalars(
                select(WorkflowAgentNodeBinding).where(
                    WorkflowAgentNodeBinding.tenant_id == self._tenant_id,
                    WorkflowAgentNodeBinding.workflow_id == workflow.id,
                    WorkflowAgentNodeBinding.workflow_version == workflow.version,
                )
            ).all()
            for binding in bindings:
                if not binding.agent_id or not binding.current_snapshot_id:
                    continue
                snapshot = self._snapshot(binding.agent_id, binding.current_snapshot_id)
                if snapshot is None:
                    continue
                soul = snapshot.config_snapshot_dict
                node.souls.append(soul)
                node.node_souls[binding.node_id] = soul
                document_refs.merge(refs_module.collect(soul))
                skill_ids.extend(self._snapshot_skill_ids(binding.agent_id, snapshot.id))
            self._apply_refs(node, document_refs, skill_ids)
        else:
            node.published = True
            config = self._session.get(AppModelConfig, app.app_model_config_id) if app.app_model_config_id else None
            if config is None:
                node.warnings.append("应用缺少模型配置")
                return node
            document = {
                "agent_mode": _loads(config.agent_mode),
                "dataset_configs": _loads(config.dataset_configs),
            }
            self._apply_refs(node, refs_module.collect(document), [])
        return node

    def _agent_node(self, agent_id: str) -> SourceNode | None:
        agent = self._session.scalar(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == self._tenant_id,
                Agent.scope == AgentScope.ROSTER,
                Agent.status == AgentStatus.ACTIVE,
            )
        )
        if agent is None or not agent.app_id:
            return None
        app = self._session.scalar(select(App).where(App.id == agent.app_id, App.tenant_id == self._tenant_id))
        if app is None:
            return None
        published = agent_has_workflow_callable_active_snapshot(session=self._session, agent=agent)
        node = SourceNode(
            key=resource_key(ResourceType.AGENT, agent.id),
            type=ResourceType.AGENT,
            id=agent.id,
            name=agent.name,
            published=published,
            meta={
                "app_id": app.id,
                "description": agent.description or "",
                "role": agent.role or "",
                "icon_type": getattr(agent.icon_type, "value", agent.icon_type),
                "icon": agent.icon,
                "icon_background": agent.icon_background,
            },
        )
        soul, skill_ids, source = self.agent_soul(agent)
        node.meta["exports_published"] = source == "snapshot"
        if soul is None:
            node.warnings.append("智能体没有可导出的配置")
            return node
        node.souls.append(soul)
        self._apply_refs(node, refs_module.collect(soul), skill_ids)
        return node

    def agent_soul(self, agent: Agent) -> tuple[dict[str, Any] | None, list[str], str]:
        """The Soul an export of ``agent`` carries, its skill ids, and which state it came from.

        Mirrors ``AgentDslService.export_agent_app`` for drafts -- the shared draft, falling back to
        the active snapshot, with draft bindings when there is a draft -- so the preview and the
        package agree. For a published export it is the active snapshot and its frozen bindings.
        """
        published = agent_has_workflow_callable_active_snapshot(session=self._session, agent=agent)
        if self._version == ExportVersion.PUBLISHED and published and agent.active_config_snapshot_id:
            snapshot = self._snapshot(agent.id, agent.active_config_snapshot_id)
            if snapshot is not None:
                return snapshot.config_snapshot_dict, self._snapshot_skill_ids(agent.id, snapshot.id), "snapshot"
        draft = self._session.scalar(
            select(AgentConfigDraft)
            .where(
                AgentConfigDraft.tenant_id == self._tenant_id,
                AgentConfigDraft.agent_id == agent.id,
                AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT,
                AgentConfigDraft.draft_owner_key == "",
            )
            .limit(1)
        )
        if draft is not None:
            skill_ids = list(
                self._session.scalars(
                    select(AgentSkillBinding.skill_id)
                    .where(AgentSkillBinding.tenant_id == self._tenant_id, AgentSkillBinding.agent_id == agent.id)
                    .order_by(AgentSkillBinding.priority)
                )
            )
            if not skill_ids and agent.active_config_snapshot_id:
                skill_ids = self._snapshot_skill_ids(agent.id, agent.active_config_snapshot_id)
            return draft.config_snapshot_dict, skill_ids, "draft"
        if agent.active_config_snapshot_id:
            snapshot = self._snapshot(agent.id, agent.active_config_snapshot_id)
            if snapshot is not None:
                return snapshot.config_snapshot_dict, self._snapshot_skill_ids(agent.id, snapshot.id), "draft"
        return None, [], "draft"

    def _skill_node(self, skill_id: str) -> SourceNode | None:
        skill = self._session.scalar(select(Skill).where(Skill.id == skill_id, Skill.tenant_id == self._tenant_id))
        if skill is None:
            return None
        return SourceNode(
            key=resource_key(ResourceType.SKILL, skill.id),
            type=ResourceType.SKILL,
            id=skill.id,
            name=skill.display_name or skill.name,
            published=skill.latest_published_version_id is not None,
            meta={
                "name": skill.name,
                "display_name": skill.display_name,
                "icon": skill.icon,
                "description": skill.description or "",
            },
        )

    def _workflow_tool_node(self, provider_id: str) -> SourceNode | None:
        provider = self._session.scalar(
            select(WorkflowToolProvider).where(
                WorkflowToolProvider.id == provider_id, WorkflowToolProvider.tenant_id == self._tenant_id
            )
        )
        if provider is None:
            return None
        workflow = self._session.scalar(
            select(Workflow).where(
                Workflow.tenant_id == self._tenant_id,
                Workflow.app_id == provider.app_id,
                Workflow.version == provider.version,
                Workflow.version != Workflow.VERSION_DRAFT,
            )
        )
        if workflow is None:
            # 已失效的版本不能退回最新版本，否则导出成功却改变实际运行行为。
            return None
        app_id = provider.app_id
        app_key = resource_key(ResourceType.APP, app_id)
        selected_app = self.node(app_key) if app_key in self._selected else None
        pinned = self._workflow_versions.get(app_id)
        if (selected_app is not None and selected_app.meta.get("workflow_id") != workflow.id) or (
            pinned is not None and pinned.id != workflow.id
        ):
            # 稳定标识让同一个历史版本反复迁移时仍可通过血缘识别。
            app_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"staffos-workflow:{self._tenant_id}:{app_id}:{workflow.id}"))
            self._workflow_sources[app_id] = provider.app_id
        self._workflow_versions[app_id] = workflow
        app_key = resource_key(ResourceType.APP, app_id)
        self._cache.pop(app_key, None)
        return SourceNode(
            key=resource_key(ResourceType.WORKFLOW_TOOL, provider.id),
            type=ResourceType.WORKFLOW_TOOL,
            id=provider.id,
            name=provider.label or provider.name,
            published=True,
            depends_on=[app_key],
            meta={"tool_name": provider.name, "app_id": app_id, "workflow_version": workflow.version},
        )

    def _api_tool_node(self, provider_id: str) -> SourceNode | None:
        provider = self._session.scalar(
            select(ApiToolProvider).where(
                ApiToolProvider.id == provider_id, ApiToolProvider.tenant_id == self._tenant_id
            )
        )
        if provider is None:
            return None
        return SourceNode(
            key=resource_key(ResourceType.API_TOOL, provider.id),
            type=ResourceType.API_TOOL,
            id=provider.id,
            name=provider.name,
            published=True,
            meta={"provider_name": provider.name},
        )

    def _mcp_node(self, provider_id: str) -> SourceNode | None:
        if not is_uuid(provider_id):
            return None
        provider = self._session.scalar(
            select(MCPToolProvider).where(
                MCPToolProvider.id == provider_id, MCPToolProvider.tenant_id == self._tenant_id
            )
        )
        if provider is None:
            return None
        return SourceNode(
            key=resource_key(ResourceType.MCP, provider.id),
            type=ResourceType.MCP,
            id=provider.id,
            name=provider.name,
            published=True,
            meta={
                "name": provider.name,
                "server_identifier": provider.server_identifier,
                # Not the URL -- that may carry a key -- but enough for the target to recognise
                # the same endpoint under another name or identifier.
                "server_url_hash": provider.server_url_hash,
                "icon": provider.icon,
            },
        )

    def _tool_credential_node(self, credential_id: str) -> SourceNode | None:
        if not is_uuid(credential_id):
            return None
        row = self._session.scalar(
            select(BuiltinToolProvider).where(
                BuiltinToolProvider.id == credential_id, BuiltinToolProvider.tenant_id == self._tenant_id
            )
        )
        if row is None:
            return None
        provider_label = provider_short_name(row.provider)
        return SourceNode(
            key=resource_key(ResourceType.TOOL_CREDENTIAL, row.id),
            type=ResourceType.TOOL_CREDENTIAL,
            id=row.id,
            name=f"{provider_label} · {row.name}",
            published=True,
            meta={
                "provider": row.provider,
                "credential_name": row.name,
                "credential_type": getattr(row.credential_type, "value", row.credential_type),
                "is_default": bool(row.is_default),
                "visibility": getattr(row.visibility, "value", row.visibility),
                "expires_at": row.expires_at,
            },
        )

    def _model_credential_node(self, credential_id: str) -> SourceNode | None:
        if not is_uuid(credential_id):
            return None
        row: ModelCredentialRow | None = self._session.scalar(
            select(ProviderCredential).where(
                ProviderCredential.id == credential_id, ProviderCredential.tenant_id == self._tenant_id
            )
        )
        if row is None:
            row = self._session.scalar(
                select(ProviderModelCredential).where(
                    ProviderModelCredential.id == credential_id,
                    ProviderModelCredential.tenant_id == self._tenant_id,
                )
            )
        if row is None:
            return None
        label = model_provider_label(row.provider_name)
        meta: dict[str, Any] = {"provider": row.provider_name, "credential_name": row.credential_name}
        if isinstance(row, ProviderModelCredential):
            model_type = getattr(row.model_type, "value", row.model_type)
            meta.update({"scope": "model", "model": row.model_name, "model_type": str(model_type)})
            name = f"{label} · {row.model_name} · {row.credential_name}"
        else:
            meta["scope"] = "provider"
            name = f"{label} · {row.credential_name}"
        return SourceNode(
            key=resource_key(ResourceType.MODEL_CREDENTIAL, row.id),
            type=ResourceType.MODEL_CREDENTIAL,
            id=row.id,
            name=name,
            published=True,
            meta=meta,
        )

    def _dataset_node(self, dataset_id: str) -> SourceNode | None:
        """A knowledge base the workspace built from uploaded files; others stay name references.

        External knowledge bases live elsewhere, and pipeline-built ones are made by a pipeline
        rather than from files, so neither can be rebuilt by uploading documents again.
        """
        if not is_uuid(dataset_id):
            return None
        dataset = self._session.scalar(
            select(Dataset).where(Dataset.id == dataset_id, Dataset.tenant_id == self._tenant_id)
        )
        if dataset is None or dataset.provider != "vendor" or dataset.runtime_mode == "rag_pipeline":
            return None
        documents = list(
            self._session.scalars(
                select(Document).where(
                    Document.dataset_id == dataset.id,
                    Document.tenant_id == self._tenant_id,
                    Document.enabled.is_(True),
                    Document.archived.is_(False),
                )
            )
        )
        files = sum(1 for document in documents if document.data_source_type == "upload_file")
        dependencies: list[str] = []
        models: list[tuple[str | None, str | None, str]] = []
        if dataset.indexing_technique == "high_quality":
            models.append((dataset.embedding_model_provider, dataset.embedding_model, "text-embedding"))
        retrieval = dataset.retrieval_model if isinstance(dataset.retrieval_model, dict) else {}
        reranking = retrieval.get("reranking_model") if retrieval.get("reranking_enable") else None
        if isinstance(reranking, dict):
            models.append((reranking.get("reranking_provider_name"), reranking.get("reranking_model_name"), "rerank"))
        for provider, model, model_type in models:
            if not provider or not model:
                continue
            credential = find_model_credential(
                self._session, tenant_id=self._tenant_id, provider=provider, model=model, model_type=model_type
            )
            if credential is not None:
                dependencies.append(resource_key(ResourceType.MODEL_CREDENTIAL, credential.id))
        node = SourceNode(
            key=resource_key(ResourceType.DATASET, dataset.id),
            type=ResourceType.DATASET,
            id=dataset.id,
            name=dataset.name,
            published=True,
            depends_on=list(dict.fromkeys(dependencies)),
            meta={
                "name": dataset.name,
                "indexing_technique": dataset.indexing_technique,
                "embedding_model_provider": dataset.embedding_model_provider,
                "embedding_model": dataset.embedding_model,
                "document_count": files,
                "skipped_documents": len(documents) - files,
            },
        )
        if len(documents) > files:
            node.warnings.append(f"{len(documents) - files} 个文档来自 Notion、网站等外部数据源，不随包迁移")
        return node

    # -- helpers ----------------------------------------------------------------------------------

    def _export_workflow(self, app: App) -> Workflow | None:
        """The workflow ``exporter`` will write: published if asked for and present, else draft."""
        if self._version == ExportVersion.PUBLISHED and app.workflow_id:
            workflow = self._session.scalar(
                select(Workflow).where(Workflow.id == app.workflow_id, Workflow.tenant_id == self._tenant_id)
            )
            if workflow is not None:
                return workflow
        return self._session.scalar(
            select(Workflow).where(
                Workflow.tenant_id == self._tenant_id,
                Workflow.app_id == app.id,
                Workflow.version == Workflow.VERSION_DRAFT,
            )
        )

    def _snapshot(self, agent_id: str, snapshot_id: str) -> AgentConfigSnapshot | None:
        return self._session.scalar(
            select(AgentConfigSnapshot).where(
                AgentConfigSnapshot.tenant_id == self._tenant_id,
                AgentConfigSnapshot.agent_id == agent_id,
                AgentConfigSnapshot.id == snapshot_id,
            )
        )

    def _snapshot_skill_ids(self, agent_id: str, snapshot_id: str) -> list[str]:
        return list(
            self._session.scalars(
                select(AgentSkillBindingSnapshot.skill_id)
                .where(
                    AgentSkillBindingSnapshot.tenant_id == self._tenant_id,
                    AgentSkillBindingSnapshot.agent_id == agent_id,
                    AgentSkillBindingSnapshot.config_snapshot_id == snapshot_id,
                )
                .order_by(AgentSkillBindingSnapshot.priority)
            )
        )

    def _apply_refs(self, node: SourceNode, document_refs: refs_module.References, skill_ids: list[str]) -> None:
        dependencies = [resource_key(ResourceType.SKILL, skill_id) for skill_id in skill_ids]
        dependencies += [
            resource_key(ResourceType.WORKFLOW_TOOL, item) for item in sorted(document_refs.workflow_tools)
        ]
        dependencies += [resource_key(ResourceType.API_TOOL, item) for item in sorted(document_refs.api_tools)]
        for reference in sorted(document_refs.mcp_providers):
            provider = find_mcp_provider(self._session, tenant_id=self._tenant_id, reference=reference)
            # A server that is gone keeps its reference as the key, so it is reported as missing.
            dependencies.append(resource_key(ResourceType.MCP, provider.id if provider else reference))
        for provider_name, credential_ids in sorted(document_refs.builtin_tools.items()):
            for credential_id in sorted(credential_ids):
                row = find_tool_credential(
                    self._session,
                    tenant_id=self._tenant_id,
                    provider=provider_name,
                    credential_id=credential_id or None,
                )
                # A provider with no credential here needs none, or was never authorised: either
                # way there is nothing to carry. A pinned credential since deleted is the same.
                if row is not None:
                    dependencies.append(resource_key(ResourceType.TOOL_CREDENTIAL, row.id))
        for model_ref in sorted(document_refs.models, key=lambda ref: (ref.provider, ref.model, ref.model_type)):
            credential = find_model_credential(
                self._session,
                tenant_id=self._tenant_id,
                provider=model_ref.provider,
                model=model_ref.model,
                model_type=model_ref.model_type,
            )
            # None: a provider the system hosts, or one never configured here -- nothing to carry.
            if credential is not None:
                dependencies.append(resource_key(ResourceType.MODEL_CREDENTIAL, credential.id))
        datasets = dict(document_refs.datasets)
        if self._include_datasets:
            for dataset_id in sorted(datasets):
                key = resource_key(ResourceType.DATASET, dataset_id)
                if self.node(key) is not None:
                    # Travels itself, so it is no longer a reference for the target to match by name.
                    dependencies.append(key)
                    del datasets[dataset_id]
        node.depends_on = [key for key in dict.fromkeys(dependencies) if key != node.key]
        node.datasets = datasets


def _loads(raw: str | None) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}
