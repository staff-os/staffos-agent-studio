"""Applying a package to this workspace.

The order of work is what makes a cascade import come out connected:

1. **Match again.** The analysis the person confirmed is a few minutes old; the strategy they
   chose is applied to what matches *now* (``matching``).
2. **Back up.** Everything about to be overwritten is exported first, with secrets, into a package
   kept on the task. If that backup cannot be made the import does not start -- an overwrite that
   cannot be undone is not one this module will perform.
3. **预分配工作流引用。** 写入前确定应用和工具的目标 ID 及名称；循环引用使用这些
   标识重连。其他资源仍按依赖顺序导入，工具的覆盖与发布策略继续跟随所属应用。
4. **重写引用。** 每份 DSL 导入前使用预分配的工作流目标和已落地资源重连：工具 ID、
   MCP 标识、凭据、技能名称及知识库。源凭据在目标不存在时移除引用，改用目标默认凭据。
5. **Put back what upstream drops.** Agents' own files are restored from ``files/`` and pinned into
   the Soul; each Agent tool is pointed at a credential here and secret values are filled back in
   (``agent_wiring``); resources that were published at the source are published here. Service API
   keys from secret-bearing packages are added to the app or agent's counterpart.

MCP servers and tool credentials are wiring rather than content: what a resource needs from the
environment to run. A fresh environment has none of it, so they are created from the package; one
that already has them keeps its own by default. An MCP server created here is connected once,
outside any transaction, to fetch its tools -- as the console does on creation -- so the nodes
calling it work straight away when the server is reachable and needs no OAuth.
6. **Remember.** Every resource written is recorded in the lineage map, so the next package of the
   same resources updates them rather than creating them again. A copy made next to the same object
   is the exception: it is a new object, and the map keeps pointing at the one that was here.

Each resource is its own unit of work. One that fails is logged and reported and the rest carry
on, because a migration of thirty resources that stops at the fourth leaves a workspace in a state
nobody chose. What depended on a failed resource still imports, with the reference left as the
source had it, and the log says so.

Ids are kept where they are free. An app imported with its source id is the same id in every
environment it is migrated to, which is what lets the second import find it without any map at
all -- and what makes a package exported back to its origin land on the originals.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import yaml
from sqlalchemy import select

from configs import dify_config
from constants import HIDDEN_VALUE
from core.db.session_factory import session_factory
from core.entities.mcp_provider import IdentityMode, MCPAuthentication, MCPConfiguration
from core.helper import encrypter
from core.plugin.entities.plugin_daemon import CredentialType
from core.tools.entities.tool_entities import ApiProviderSchemaType, WorkflowToolParameterConfiguration
from core.tools.tool_file_manager import ToolFileManager
from core.tools.tool_manager import ToolManager
from enums import DeploymentEdition
from events.app_event import app_model_config_was_updated
from graphon.model_runtime.entities.model_entities import ModelType
from libs.datetime_utils import naive_utc_now
from models.account import Account
from models.agent import (
    Agent,
    AgentConfigDraft,
    AgentConfigDraftType,
    AgentConfigSnapshot,
    AgentScope,
    AgentStatus,
)
from models.agent_config_entities import AgentSoulConfig
from models.dataset import Dataset
from models.enums import PermissionEnum
from models.model import App, AppMode, AppModelConfig, IconType, load_annotation_reply_config
from models.provider import ProviderCredential, ProviderModelCredential
from models.skill import Skill
from models.tools import ApiToolProvider, BuiltinToolProvider, MCPToolProvider, WorkflowToolProvider
from models.workflow import Workflow
from extensions.ext_application_services import application_services
from machinery.context import RequestContext
from services.agent.composer_service import AgentComposerService
from services.agent.dsl_entities import AgentPackage
from services.agent.dsl_service import AgentDslService
from services.app_dsl_service import AppDslService
from services.entities.agent_entities import ComposerSavePayload, ComposerSaveStrategy, ComposerVariant
from services.entities.dsl_entities import ImportStatus
from services.errors.app_model_config import ProviderNotFoundError
from services.file_service import FileService
from services.knowledge.entities.knowledge_entities import (
    DataSource,
    FileInfo,
    InfoList,
    KnowledgeConfig,
    ProcessRule,
    RetrievalModel,
)
from services.model_provider.service import ModelProviderService
from services.skill_management_service import (
    SkillCreatePayload,
    SkillManagementService,
    SkillMetadataPayload,
    SkillPublishPayload,
    validate_skill_name,
)
from services.tools.api_tools_manage_service import ApiToolManageService
from services.tools.builtin_tools_manage_service import BuiltinToolManageService
from services.tools.mcp_tools_manage_service import MCPToolManageService, ServerUrlValidationResult
from services.tools.workflow_tools_manage_service import WorkflowToolManageService
from services.workflow_service import WorkflowService
from staffos.skill_drafts import restore_skill_draft

from . import refs as refs_module
from .agent_wiring import Wiring, bind_tool_credentials, package_souls, provider_authorised, restore_secrets
from .app_api_keys import read_app_api_keys, restore_app_api_keys
from .carryover import carry_over, keep_target_datasets
from .catalog import (
    find_tool_credential,
    is_uuid,
    model_provider_aliases,
    model_provider_label,
    model_type_literals,
    model_type_of,
    provider_aliases,
)
from .exporter import Exporter
from .matching import AUTO, COPY, CREATE, OVERWRITE, SKIP, Match, Matcher, allowed_strategies, suggested_strategy
from .models import MigrationLogLevel, MigrationResourceMap
from .package import ExportVersion, PackageReader, PackageResource, ResourceType, resource_key
from .planner import match_datasets

logger = logging.getLogger(__name__)

LogFn = Callable[[MigrationLogLevel, str, str | None], None]

WORKFLOW_MODES = (AppMode.WORKFLOW, AppMode.ADVANCED_CHAT)
_ORDER = {
    ResourceType.MODEL_CREDENTIAL: 0,
    ResourceType.TOOL_CREDENTIAL: 0,
    ResourceType.MCP: 0,
    ResourceType.SKILL: 0,
    ResourceType.API_TOOL: 1,
    # After the model credentials its embedding model runs with, before the apps that search it.
    ResourceType.DATASET: 1,
    ResourceType.APP: 2,
    ResourceType.WORKFLOW_TOOL: 3,
    ResourceType.AGENT: 4,
}
#: The console's limit on knowledge base names.
_DATASET_NAME_MAX = 40
#: ``tool_mcp_providers`` column limits.
_MCP_NAME_MAX, _MCP_IDENTIFIER_MAX = 40, 64
_COPY_SUFFIX = "（副本）"
_PUBLISH_NOTE = "资源迁移导入"

CREATED = "created"
OVERWRITTEN = "overwritten"
COPIED = "copied"
SKIPPED = "skipped"
FAILED = "failed"


class ImportAbortedError(Exception):
    """The import cannot start. Nothing has been written."""


@dataclass
class ImportOptions:
    strategies: dict[str, str] = field(default_factory=dict)
    #: Publish what was published at the source. Meaningful only for a published package, and off
    #: unless asked for: an import lands as drafts, so nothing live changes until someone publishes.
    publish: bool = False
    #: Resource key -> the resource here the person confirmed it may overwrite, as the plan showed
    #: it. Nothing else is updated in place, whatever the strategies say: not a match that only
    #: appeared after the plan was shown, nor one that now points at a different resource.
    confirmed_overwrites: dict[str, str] = field(default_factory=dict)
    #: Resource key -> what the person typed in for it, decrypted: an MCP server's ``server_url``
    #: and ``headers`` for this environment (see ``planner._inputs``). Wins over the package.
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class ResourceOutcome:
    key: str
    type: str
    name: str
    action: str
    target_id: str | None = None
    target_name: str | None = None
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class ImportOutcome:
    results: list[ResourceOutcome]
    backup: bytes | None = None

    @property
    def counts(self) -> dict[str, int]:
        counts = {CREATED: 0, OVERWRITTEN: 0, COPIED: 0, SKIPPED: 0, FAILED: 0}
        for result in self.results:
            counts[result.action] = counts.get(result.action, 0) + 1
        counts["total"] = len(self.results)
        return counts


def dependency_order(resources: list[PackageResource]) -> tuple[list[PackageResource], list[str]]:
    """Resources with every in-package dependency ahead of its dependents, and any cycle members.

    Among resources that are ready at the same time, the type order breaks the tie, so a skill is
    never left waiting behind an unrelated app. A cycle -- an app calling a workflow tool that runs
    that same app, say -- cannot be ordered; its members are released in type order and reported.
    """
    packaged = {resource.key for resource in resources}
    deps = {
        resource.key: {key for key in resource.depends_on if key in packaged and key != resource.key}
        for resource in resources
    }
    pending = sorted(resources, key=lambda item: _ORDER[item.type])
    done: set[str] = set()
    ordered: list[PackageResource] = []
    cyclic: list[str] = []
    while pending:
        ready = next((item for item in pending if deps[item.key] <= done), None)
        if ready is None:
            ready = pending[0]
            cyclic.append(ready.key)
        pending.remove(ready)
        ordered.append(ready)
        done.add(ready.key)
    return ordered, cyclic


class Importer:
    def __init__(
        self,
        *,
        tenant_id: str,
        account_id: str,
        task_id: str,
        reader: PackageReader,
        options: ImportOptions,
        log: LogFn,
        progress: Callable[[int], None] | None = None,
        on_backup: Callable[[bytes], None] | None = None,
    ) -> None:
        self._tenant_id = tenant_id
        self._account_id = account_id
        self._on_backup = on_backup
        self._task_id = task_id
        self._reader = reader
        self._manifest = reader.manifest
        self._options = options
        self._log = log
        self._progress = progress or (lambda _value: None)
        self._source_tenant_id = self._manifest.source.tenant_id
        self._publish = options.publish and self._manifest.options.version == ExportVersion.PUBLISHED
        self._remap = refs_module.Remap()
        self._skill_names: dict[str, str] = {}
        self._known_dataset_ids: set[str] | None = None
        #: App ids this import published -- the only ones whose workflow tool may change with them.
        self._published_apps: set[str] = set()
        #: Target id of every packaged resource that has one here, whatever its strategy was.
        self._targets: dict[str, str] = {}
        self._planned_apps: dict[str, str] = {}
        self._planned_tools: dict[str, tuple[str, str]] = {}
        #: Keys of resources copied next to the same object (see ``_is_fork``).
        self._forks: set[str] = set()
        self._outcomes: dict[str, str] = {}
        self._uploaded_files: dict[tuple[str, str], str] = {}
        self._account: Account | None = None
        #: Per resource, what ``agent_wiring`` put back -- upstream still warns it is missing.
        self._wiring: dict[str, Wiring] = {}
        self._known_credentials: set[str] = set()
        self._credential_lookups: dict[tuple[str, str | None], tuple[str, str] | None] = {}

    # -- the run ----------------------------------------------------------------------------------

    def run(self) -> ImportOutcome:
        self._account = self._load_account()
        ordered, cyclic = dependency_order(list(self._manifest.resources))

        with session_factory.create_session() as session:
            matcher = Matcher(session, tenant_id=self._tenant_id, source_tenant_id=self._source_tenant_id)
            matches = {resource.key: matcher.match(resource) for resource in ordered}
            for dataset in match_datasets(session, tenant_id=self._tenant_id, manifest=self._manifest):
                if dataset["target_id"]:
                    self._remap.dataset_ids[dataset["id"]] = dataset["target_id"]
                    if dataset["target_id"] != dataset["id"]:
                        self._log(
                            MigrationLogLevel.INFO,
                            f"知识库「{dataset['name']}」已关联到本环境的同名知识库",
                            None,
                        )
                else:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"本环境没有名为「{dataset['name'] or dataset['id']}」的知识库，引用它的节点导入后需重新选择",
                        dataset["referenced_by"][0] if dataset["referenced_by"] else None,
                    )

        strategies = {resource.key: self._strategy(resource, matches[resource.key]) for resource in ordered}
        self._plan_workflow_targets(ordered, matches, strategies)
        for key in cyclic:
            self._log(MigrationLogLevel.INFO, f"{key} 处于循环依赖中，使用预分配的工作流工具标识重连", key)
        backup = self._backup(ordered, matches, strategies)
        if backup is not None and self._on_backup is not None:
            # Stored before the first write, so a run that dies halfway still leaves the way back.
            self._on_backup(backup)

        results: list[ResourceOutcome] = []
        for index, resource in enumerate(ordered, start=1):
            results.append(self._apply(resource, matches[resource.key], strategies[resource.key]))
            self._progress(10 + int(index * 85 / max(len(ordered), 1)))
        return ImportOutcome(results=results, backup=backup)

    def _plan_workflow_targets(
        self, resources: list[PackageResource], matches: dict[str, Match | None], strategies: dict[str, str]
    ) -> None:
        """写入前固定应用、工具标识和名称，让相互引用的工作流无需等待对方落地。"""
        apps = {item.key: item for item in resources if item.type == ResourceType.APP}
        with session_factory.create_session() as session:
            for key, resource in apps.items():
                match, strategy = matches[key], strategies[key]
                if match is not None and strategy in (SKIP, OVERWRITE):
                    self._planned_apps[key] = match.target_id
                elif strategy != SKIP:
                    keep_id = strategy == CREATE and session.get(App, resource.id) is None
                    self._planned_apps[key] = resource.id if keep_id else str(uuid4())

            taken = set(
                session.scalars(
                    select(WorkflowToolProvider.name).where(WorkflowToolProvider.tenant_id == self._tenant_id)
                )
            )
            reserved_ids: set[str] = set()
            for resource in resources:
                if resource.type != ResourceType.WORKFLOW_TOOL:
                    continue
                app_key = resource_key(ResourceType.APP, str(resource.meta.get("app_id")))
                app_id = self._planned_apps.get(app_key)
                if app_id is None:
                    continue
                existing = session.scalar(
                    select(WorkflowToolProvider).where(
                        WorkflowToolProvider.tenant_id == self._tenant_id,
                        WorkflowToolProvider.app_id == app_id,
                    )
                )
                wanted = str(resource.meta.get("tool_name") or resource.name)
                if existing is not None:
                    app = apps[app_key]
                    updates_live = strategies[app_key] != SKIP and self._publish and app.published
                    name = (
                        wanted if updates_live and (wanted == existing.name or wanted not in taken) else existing.name
                    )
                    provider_id = existing.id
                else:
                    name, suffix = wanted, 2
                    while name in taken:
                        name, suffix = f"{wanted}_{suffix}", suffix + 1
                    id_free = resource.id not in reserved_ids and session.get(WorkflowToolProvider, resource.id) is None
                    provider_id = resource.id if id_free else str(uuid4())
                taken.add(name)
                reserved_ids.add(provider_id)
                self._planned_tools[resource.key] = provider_id, name
                self._remap.tool_ids[resource.id] = provider_id
                self._remap.tool_names[resource.id] = name

    def _load_account(self) -> Account:
        with session_factory.create_session() as session:
            account = session.get(Account, self._account_id)
            if account is None:
                raise ImportAbortedError("发起导入的账号已不存在")
            account.set_tenant_id_with_session(self._tenant_id, session=session)
        if account.current_tenant_id != self._tenant_id:
            raise ImportAbortedError("发起导入的账号已不在该工作空间")
        return account

    def _strategy(self, resource: PackageResource, match: Match | None) -> str:
        allowed = allowed_strategies(resource, match)
        chosen = self._options.strategies.get(resource.key) or suggested_strategy(resource, match)
        if chosen == CREATE and match is not None:
            chosen = suggested_strategy(resource, match)
        if chosen not in allowed:
            fallback = suggested_strategy(resource, match)
            self._log(
                MigrationLogLevel.WARNING,
                f"「{resource.name}」在本环境的状态已变化，所选策略 {chosen} 不再可用，改为 {fallback}",
                resource.key,
            )
            chosen = fallback
        if chosen == OVERWRITE and (
            match is None or self._options.confirmed_overwrites.get(resource.key) != match.target_id
        ):
            fallback = COPY if COPY in allowed else SKIP
            target = f"「{match.target_name}」" if match is not None else ""
            self._log(
                MigrationLogLevel.WARNING,
                f"「{resource.name}」未确认覆盖{target}，改为{'创建副本' if fallback == COPY else '跳过'}",
                resource.key,
            )
            chosen = fallback
        return chosen

    def _backup(
        self, ordered: list[PackageResource], matches: dict[str, Match | None], strategies: dict[str, str]
    ) -> bytes | None:
        targets: list[str] = []
        for resource in ordered:
            if resource.type == ResourceType.WORKFLOW_TOOL:
                # A tool follows its app, so the tool that gets overwritten is the one on the app
                # being overwritten -- not necessarily the one the tool itself matched.
                app_key = resource_key(ResourceType.APP, str(resource.meta.get("app_id")))
                app_match = matches.get(app_key)
                if app_match is not None and strategies.get(app_key) == OVERWRITE:
                    with session_factory.create_session() as session:
                        tool_id = session.scalar(
                            select(WorkflowToolProvider.id).where(
                                WorkflowToolProvider.tenant_id == self._tenant_id,
                                WorkflowToolProvider.app_id == app_match.target_id,
                            )
                        )
                    if tool_id:
                        targets.append(resource_key(ResourceType.WORKFLOW_TOOL, tool_id))
                continue
            match = matches[resource.key]
            if match is not None and strategies[resource.key] == OVERWRITE:
                targets.append(resource_key(resource.type, match.target_id))
        if not targets:
            return None
        self._log(MigrationLogLevel.INFO, f"覆盖前备份 {len(targets)} 个将被覆盖的资源", None)
        exporter = Exporter(
            tenant_id=self._tenant_id,
            version=self._manifest.options.version,
            include_secrets=True,
            log=lambda level, message, key: self._log(level, f"[备份] {message}", key),
        )
        result = exporter.export(targets, exported_by=self._account_id, cascade=False)
        if result.failed:
            raise ImportAbortedError(f"有 {len(result.failed)} 个资源备份失败，为避免无法回退，本次导入未执行")
        self._log(MigrationLogLevel.INFO, "备份完成，可在任务详情中下载备份包用于回退", None)
        return result.payload

    def _apply(self, resource: PackageResource, match: Match | None, strategy: str) -> ResourceOutcome:
        outcome = ResourceOutcome(key=resource.key, type=resource.type.value, name=resource.name, action=SKIPPED)
        try:
            if strategy == SKIP:
                if match is not None:
                    self._targets[resource.key] = match.target_id
                    self._map_reference(resource, match.target_id, match.target_name)
                    outcome.target_id, outcome.target_name = match.target_id, match.target_name
                    outcome.message = "已存在，保留本环境的版本"
                else:
                    outcome.message = "按策略跳过，未导入"
                self._log(MigrationLogLevel.INFO, f"跳过「{resource.name}」：{outcome.message}", resource.key)
            else:
                app_keys = (
                    read_app_api_keys(self._reader, resource)
                    if resource.type in (ResourceType.APP, ResourceType.AGENT)
                    and not (strategy == COPY and self._is_fork(resource, match, COPIED))
                    else ()
                )
                handler = {
                    ResourceType.SKILL: self._import_skill,
                    ResourceType.API_TOOL: self._import_api_tool,
                    ResourceType.APP: self._import_app,
                    ResourceType.WORKFLOW_TOOL: self._import_workflow_tool,
                    ResourceType.AGENT: self._import_agent,
                    ResourceType.MCP: self._import_mcp,
                    ResourceType.TOOL_CREDENTIAL: self._import_tool_credential,
                    ResourceType.MODEL_CREDENTIAL: self._import_model_credential,
                    ResourceType.DATASET: self._import_dataset,
                }[resource.type]
                action, target_id, target_name = handler(resource, match, strategy)
                outcome.action, outcome.target_id, outcome.target_name = action, target_id, target_name
                if target_id:
                    self._targets[resource.key] = target_id
                    if self._is_fork(resource, match, action):
                        self._forks.add(resource.key)
                    else:
                        self._record_lineage(resource, target_id)
                if app_keys and target_id:
                    restored = restore_app_api_keys(
                        tenant_id=self._tenant_id, resource_type=resource.type, target_id=target_id, keys=app_keys
                    )
                    if restored.added:
                        self._log(MigrationLogLevel.INFO, f"已迁移 {restored.added} 个应用 API Key", resource.key)
                    if restored.conflicts:
                        self._log(
                            MigrationLogLevel.WARNING,
                            f"{restored.conflicts} 个应用 API Key 在目标环境中已被占用，未迁移",
                            resource.key,
                        )
                self._log(
                    MigrationLogLevel.INFO,
                    f"{_ACTION_LABELS[action]}「{target_name or resource.name}」",
                    resource.key,
                )
        except Exception as exc:
            logger.exception("resource migration: importing %s failed", resource.key)
            outcome.action, outcome.message = FAILED, str(exc)
            self._log(MigrationLogLevel.ERROR, f"导入「{resource.name}」失败：{exc}", resource.key)
            dependents = [item.name for item in self._manifest.resources if resource.key in item.depends_on]
            if dependents:
                self._log(
                    MigrationLogLevel.WARNING,
                    f"依赖它的 {'、'.join(dependents)} 将继续导入，相关引用需导入后检查",
                    resource.key,
                )
        self._outcomes[resource.key] = outcome.action
        return outcome

    def _map_reference(self, resource: PackageResource, target_id: str, target_name: str | None) -> None:
        """Record what other DSLs must now call this resource."""
        if resource.type in (ResourceType.WORKFLOW_TOOL, ResourceType.API_TOOL):
            self._remap.tool_ids[resource.id] = target_id
            source_name = resource.meta.get("tool_name") or resource.meta.get("provider_name")
            if target_name and source_name and target_name != source_name:
                self._remap.tool_names[resource.id] = target_name
        elif resource.type == ResourceType.SKILL:
            with session_factory.create_session() as session:
                name = session.scalar(select(Skill.name).where(Skill.id == target_id))
            source_name = resource.meta.get("name")
            if name and source_name and name != source_name:
                self._skill_names[source_name] = name
        elif resource.type == ResourceType.MCP:
            with session_factory.create_session() as session:
                identifier = session.scalar(
                    select(MCPToolProvider.server_identifier).where(
                        MCPToolProvider.tenant_id == self._tenant_id, MCPToolProvider.id == target_id
                    )
                )
            if identifier:
                # References name a server by identifier, or by row id in older documents.
                self._remap.mcp_ids[resource.id] = identifier
                if resource.meta.get("server_identifier"):
                    self._remap.mcp_ids[str(resource.meta["server_identifier"])] = identifier
        elif resource.type == ResourceType.TOOL_CREDENTIAL:
            self._remap.credential_ids[resource.id] = target_id
            self._known_credentials.add(target_id)
        elif resource.type == ResourceType.DATASET:
            self._remap.dataset_ids[resource.id] = target_id
            if self._known_dataset_ids is not None:
                self._known_dataset_ids.add(target_id)

    def _is_fork(self, resource: PackageResource, match: Match | None, action: str) -> bool:
        """A copy made next to the same object, rather than next to a stranger that shares its name.

        It is not this resource's counterpart here -- the matched one still is -- so recording it
        would make the next import of the same package update the copy instead, and an export of
        the copy claim to be the original. A workflow tool is a fork when the app it runs is one.
        """
        if action != COPIED:
            return False
        if resource.type == ResourceType.WORKFLOW_TOOL:
            return resource_key(ResourceType.APP, str(resource.meta.get("app_id"))) in self._forks
        return match is not None and match.by in ("lineage", "id")

    def _record_lineage(self, resource: PackageResource, target_id: str) -> None:
        with session_factory.create_session() as session:
            row = session.scalar(
                select(MigrationResourceMap).where(
                    MigrationResourceMap.tenant_id == self._tenant_id,
                    MigrationResourceMap.resource_type == resource.type.value,
                    MigrationResourceMap.source_tenant_id == self._source_tenant_id,
                    MigrationResourceMap.source_id == resource.id,
                )
            )
            if row is None:
                row = MigrationResourceMap(
                    tenant_id=self._tenant_id,
                    resource_type=resource.type.value,
                    source_tenant_id=self._source_tenant_id,
                    source_id=resource.id,
                    target_id=target_id,
                )
                session.add(row)
            row.target_id = target_id
            row.last_task_id = self._task_id
            origin = resource.origin
            row.origin_tenant_id = origin.tenant_id if origin else self._source_tenant_id
            row.origin_id = origin.id if origin else resource.id
            session.commit()

    # -- skills -----------------------------------------------------------------------------------

    def _import_skill(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        archive = self._reader.read_resource(resource)
        meta = resource.meta
        service = SkillManagementService()
        user_id = self._account_id
        display_name = str(meta.get("display_name") or resource.name)
        description = str(meta.get("description") or "")
        icon = str(meta.get("icon") or "📄")
        tags = [str(tag) for tag in meta.get("tags") or []]

        if strategy == OVERWRITE and match is not None:
            skill_id, action = match.target_id, OVERWRITTEN
            service.update_metadata(
                tenant_id=self._tenant_id,
                user_id=user_id,
                skill_id=skill_id,
                payload=SkillMetadataPayload(display_name=display_name, icon=icon, tags=tags),
            )
        else:
            name = validate_skill_name(str(meta.get("name") or resource.name))
            action = CREATED
            if strategy == COPY:
                name, display_name, action = self._free_skill_name(name), f"{display_name}{_COPY_SUFFIX}", COPIED
            created = service.create_skill(
                tenant_id=self._tenant_id,
                user_id=user_id,
                payload=SkillCreatePayload(
                    name=name, display_name=display_name, icon=icon, description=description, tags=tags
                ),
            )
            skill_id = str(created["id"])

        target_name = self._restore_skill_draft(
            service, skill_id=skill_id, archive=archive, display_name=display_name, description=description
        )
        source_name = meta.get("name")
        if source_name and target_name != source_name:
            self._skill_names[source_name] = target_name
        if self._publish and resource.published:
            service.publish_skill(
                tenant_id=self._tenant_id,
                user_id=user_id,
                skill_id=skill_id,
                payload=SkillPublishPayload(publish_note=_PUBLISH_NOTE),
            )
            self._log(MigrationLogLevel.INFO, f"技能「{display_name}」已发布新版本", resource.key)
        return action, skill_id, display_name

    def _restore_skill_draft(
        self, service: SkillManagementService, *, skill_id: str, archive: bytes, display_name: str, description: str
    ) -> str:
        """Replace the skill's draft with the archive, keeping the skill's own name (``staffos.skill_drafts``)."""
        return restore_skill_draft(
            service,
            tenant_id=self._tenant_id,
            account_id=self._account_id,
            skill_id=skill_id,
            archive=archive,
            display_name=display_name,
            description=description,
        )

    def _free_skill_name(self, name: str) -> str:
        with session_factory.create_session() as session:
            taken = set(session.scalars(select(Skill.name).where(Skill.tenant_id == self._tenant_id)))
        for index in range(1, 1000):
            suffix = "-copy" if index == 1 else f"-copy-{index}"
            candidate = f"{name[: 64 - len(suffix)]}{suffix}"
            if candidate not in taken:
                return candidate
        raise ValueError("无法为技能副本生成不重复的名称")

    # -- API tools --------------------------------------------------------------------------------

    def _import_api_tool(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        document = json.loads(self._reader.read_resource(resource))
        credentials = dict(document.get("credentials") or {})
        credentials.setdefault("auth_type", "none")
        # The key typed into the import plan, when the package came without it.
        typed = (self._options.settings.get(resource.key) or {}).get("credentials") or {}
        credentials.update({name: value for name, value in typed.items() if isinstance(value, str) and value})
        missing = [name for name in resource.meta.get("missing_secrets") or [] if not credentials.get(name)]
        schema_type = ApiProviderSchemaType(document.get("schema_type") or ApiProviderSchemaType.OPENAPI.value)
        icon: dict[str, Any] = dict(document.get("icon") or {})
        schema = str(document.get("schema") or "")
        privacy_policy = str(document.get("privacy_policy") or "")
        custom_disclaimer = str(document.get("custom_disclaimer") or "")
        labels = [str(label) for label in document.get("labels") or []]
        if strategy == OVERWRITE and match is not None:
            if not resource.meta.get("credentials_included"):
                # Keep the key this environment already has rather than blanking it.
                existing = ToolManager.user_get_api_provider(
                    provider=match.target_name, tenant_id=self._tenant_id, mask=False
                )
                credentials = {**(existing.get("credentials") or {}), **credentials}
            ApiToolManageService.update_api_tool_provider(
                user_id=self._account_id,
                tenant_id=self._tenant_id,
                provider_name=match.target_name,
                original_provider=match.target_name,
                icon=icon,
                credentials=credentials,
                _schema_type=schema_type,
                schema=schema,
                privacy_policy=privacy_policy,
                custom_disclaimer=custom_disclaimer,
                labels=labels,
            )
            self._map_reference(resource, match.target_id, match.target_name)
            return OVERWRITTEN, match.target_id, match.target_name

        name = str(document.get("name") or resource.name)
        ApiToolManageService.create_api_tool_provider(
            user_id=self._account_id,
            tenant_id=self._tenant_id,
            provider_name=name,
            icon=icon,
            credentials=credentials,
            schema_type=schema_type,
            schema=schema,
            privacy_policy=privacy_policy,
            custom_disclaimer=custom_disclaimer,
            labels=labels,
        )
        with session_factory.create_session() as session:
            target_id = session.scalar(
                select(ApiToolProvider.id).where(
                    ApiToolProvider.tenant_id == self._tenant_id, ApiToolProvider.name == name
                )
            )
        if target_id is None:
            raise LookupError("自定义工具创建后未找到")
        if missing or (
            # A package from before the plan could ask for the key says only that it has none.
            "missing_secrets" not in resource.meta and not resource.meta.get("credentials_included") and not typed
        ):
            self._log(
                MigrationLogLevel.WARNING,
                f"自定义工具「{name}」缺少鉴权密钥：请在「工具 → 自定义」中重新填写，用到它的节点才能运行",
                resource.key,
            )
        self._map_reference(resource, target_id, name)
        return CREATED, target_id, name

    # -- MCP servers ------------------------------------------------------------------------------

    def _import_mcp(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        document = json.loads(self._reader.read_resource(resource))
        settings = self._options.settings.get(resource.key) or {}
        server_url = str(settings.get("server_url") or document.get("server_url") or "").strip()
        headers: dict[str, str] = {}
        for source in (document.get("headers") or {}, settings.get("headers") or {}):
            for key, value in source.items():
                if isinstance(value, str) and value.strip():
                    headers[str(key)] = value
        configuration = MCPConfiguration(
            timeout=float(document.get("timeout") or 30),
            sse_read_timeout=float(document.get("sse_read_timeout") or 300),
        )
        icon, icon_type, icon_background = _mcp_icon(document.get("icon"))
        client = document.get("authentication") or {}
        authentication = (
            MCPAuthentication(client_id=str(client["client_id"]), client_secret=client.get("client_secret"))
            if isinstance(client, dict) and client.get("client_id")
            else None
        )
        identity_mode = _identity_mode(document.get("identity_mode"))
        missing_headers = [name for name in document.get("header_names") or [] if name not in headers]

        if strategy == OVERWRITE and match is not None:
            with session_factory.create_session() as session:
                row = session.scalar(
                    select(MCPToolProvider).where(
                        MCPToolProvider.tenant_id == self._tenant_id, MCPToolProvider.id == match.target_id
                    )
                )
                if row is None:
                    raise LookupError("目标 MCP 服务不存在")
                entity = row.to_entity()
                current_url, current_headers = entity.decrypt_server_url(), dict(entity.decrypt_headers())
                current_hash, name, identifier = row.server_url_hash, row.name, row.server_identifier
            # The server keeps its name and identifier -- other apps here call it by them -- and
            # whatever the package leaves blank: its URL, and header values the package lacks.
            final_url = server_url or current_url
            final_headers = {**current_headers, **headers} if headers else None
            validation = None
            new_hash = hashlib.sha256(final_url.encode()).hexdigest()
            if new_hash != current_hash:
                validation = ServerUrlValidationResult(
                    needs_validation=False,
                    encrypted_server_url=encrypter.encrypt_token(self._tenant_id, final_url),
                    server_url_hash=new_hash,
                )
            with session_factory.create_session() as session, session.begin():
                MCPToolManageService(session=session).update_provider(
                    tenant_id=self._tenant_id,
                    provider_id=match.target_id,
                    name=name,
                    server_url=final_url,
                    icon=icon,
                    icon_type=icon_type,
                    icon_background=icon_background,
                    server_identifier=identifier,
                    headers=final_headers,
                    configuration=configuration,
                    authentication=authentication,
                    validation_result=validation,
                    identity_mode=identity_mode,
                )
            self._connect_mcp(resource, match.target_id, final_url, final_headers or current_headers, configuration)
            self._map_reference(resource, match.target_id, name)
            return OVERWRITTEN, match.target_id, name

        if not server_url:
            raise ValueError(
                "迁移包不含该 MCP 服务的地址（导出时未包含密钥），请在导入计划里填写本环境的服务地址后重新导入"
            )
        name, identifier = self._free_mcp_names(
            str(document.get("name") or resource.name),
            str(document.get("server_identifier") or resource.meta.get("server_identifier") or ""),
            copy=strategy == COPY,
        )
        with session_factory.create_session() as session, session.begin():
            MCPToolManageService(session=session).create_provider(
                tenant_id=self._tenant_id,
                name=name,
                server_url=server_url,
                user_id=self._account_id,
                icon=icon,
                icon_type=icon_type,
                icon_background=icon_background,
                server_identifier=identifier,
                configuration=configuration,
                authentication=authentication,
                headers=headers,
                identity_mode=identity_mode,
            )
        with session_factory.create_session() as session:
            target_id = session.scalar(
                select(MCPToolProvider.id).where(
                    MCPToolProvider.tenant_id == self._tenant_id, MCPToolProvider.server_identifier == identifier
                )
            )
        if target_id is None:
            raise LookupError("MCP 服务创建后未找到")
        if missing_headers:
            self._log(
                MigrationLogLevel.WARNING,
                f"MCP 服务「{name}」缺少请求头 {'、'.join(missing_headers)} 的值（迁移包中没有），"
                "请在「工具 → MCP」中补填",
                resource.key,
            )
        self._connect_mcp(resource, target_id, server_url, headers, configuration)
        self._map_reference(resource, target_id, name)
        return (COPIED if strategy == COPY else CREATED), target_id, name

    def _connect_mcp(
        self,
        resource: PackageResource,
        provider_id: str,
        server_url: str,
        headers: dict[str, str],
        configuration: MCPConfiguration,
    ) -> None:
        """Fetch the server's tools, outside any transaction, as the console does on creation.

        Without its tool list a server is one no node can call. Best effort: a server this worker
        cannot reach, or one that wants OAuth, is left for somebody to connect from the console.
        """
        try:
            result = MCPToolManageService.reconnect_with_url(
                server_url=server_url,
                headers=headers,
                timeout=configuration.timeout,
                sse_read_timeout=configuration.sse_read_timeout,
            )
        except Exception as exc:
            logger.warning("resource migration: connecting MCP server %s failed", provider_id, exc_info=True)
            self._log(
                MigrationLogLevel.WARNING,
                f"MCP 服务「{resource.name}」已写入，但连接失败：{exc}。"
                "请确认本环境能访问该地址后，在「工具 → MCP」中重新连接",
                resource.key,
            )
            return
        with session_factory.create_session() as session, session.begin():
            row = session.scalar(
                select(MCPToolProvider).where(
                    MCPToolProvider.tenant_id == self._tenant_id, MCPToolProvider.id == provider_id
                )
            )
            if row is not None:
                row.authed, row.tools = result.authed, result.tools
        if result.authed:
            try:
                count = len(json.loads(result.tools or "[]"))
            except ValueError:
                count = 0
            self._log(MigrationLogLevel.INFO, f"MCP 服务「{resource.name}」已连接，获取到 {count} 个工具", resource.key)
        else:
            self._log(
                MigrationLogLevel.WARNING,
                f"MCP 服务「{resource.name}」需要授权才能使用：请在「工具 → MCP」中完成授权",
                resource.key,
            )

    def _free_mcp_names(self, name: str, identifier: str, *, copy: bool) -> tuple[str, str]:
        with session_factory.create_session() as session:
            rows = session.execute(
                select(MCPToolProvider.name, MCPToolProvider.server_identifier).where(
                    MCPToolProvider.tenant_id == self._tenant_id
                )
            ).all()
        names = {row[0] for row in rows}
        identifiers = {row[1] for row in rows}
        if copy or name in names:
            name = _free_name(name, names, _MCP_NAME_MAX, _COPY_SUFFIX)
        if not identifier or identifier in identifiers:
            identifier = _free_name(identifier or "mcp", identifiers, _MCP_IDENTIFIER_MAX, "-copy")
            self._log(MigrationLogLevel.WARNING, f"MCP 服务标识已被占用，新服务的标识为 {identifier}", None)
        return name, identifier

    # -- tool credentials -------------------------------------------------------------------------

    def _import_tool_credential(
        self, resource: PackageResource, match: Match | None, strategy: str
    ) -> tuple[str, str, str]:
        meta = resource.meta
        provider = str(meta.get("provider") or "")
        if resource.path is None:
            raise ValueError("迁移包不含该凭据的值（导出时未包含密钥），无法在本环境新建；请在「工具」中为该工具授权")
        values = dict(json.loads(self._reader.read_resource(resource)).get("credentials") or {})
        if strategy == OVERWRITE and match is not None:
            BuiltinToolManageService.update_builtin_tool_provider(
                user_id=self._account_id,
                tenant_id=self._tenant_id,
                provider=provider,
                credential_id=match.target_id,
                credentials=values,
            )
            self._map_reference(resource, match.target_id, match.target_name)
            return OVERWRITTEN, match.target_id, match.target_name

        with session_factory.create_session() as session:
            taken = set(
                session.scalars(
                    select(BuiltinToolProvider.name).where(
                        BuiltinToolProvider.tenant_id == self._tenant_id,
                        BuiltinToolProvider.provider.in_(provider_aliases(provider)),
                    )
                )
            )
        wanted = str(meta.get("credential_name") or "")
        name = _free_name(wanted, taken, 256, "-copy") if wanted and wanted in taken else wanted
        visibility = str(meta.get("visibility") or "")
        result = BuiltinToolManageService.add_builtin_tool_provider(
            user_id=self._account_id,
            api_type=CredentialType.of(str(meta.get("credential_type") or "api-key")),
            tenant_id=self._tenant_id,
            provider=provider,
            credentials=values,
            expires_at=int(meta.get("expires_at") or -1),
            name=name or None,
            visibility=visibility if visibility in (PermissionEnum.ONLY_ME, PermissionEnum.ALL_TEAM) else None,
        )
        target_id = str(result["id"])
        if strategy == CREATE and meta.get("is_default"):
            # Only when nothing here is the default yet: which credential the tools already in
            # this workspace run with is not this import's to change.
            with session_factory.create_session() as session:
                has_default = session.scalar(
                    select(BuiltinToolProvider.id).where(
                        BuiltinToolProvider.tenant_id == self._tenant_id,
                        BuiltinToolProvider.provider.in_(provider_aliases(provider)),
                        BuiltinToolProvider.is_default.is_(True),
                    )
                )
            if has_default is None:
                BuiltinToolManageService.set_default_provider(
                    tenant_id=self._tenant_id, provider=provider, id=target_id
                )
        with session_factory.create_session() as session:
            target_name = session.scalar(select(BuiltinToolProvider.name).where(BuiltinToolProvider.id == target_id))
        self._map_reference(resource, target_id, target_name)
        return (COPIED if strategy == COPY else CREATED), target_id, str(target_name or name or resource.name)

    # -- knowledge bases --------------------------------------------------------------------------

    def _import_dataset(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        """A knowledge base with its settings, its documents uploaded again and indexed in the background.

        Through upstream's services, as if somebody created it in the console and uploaded the files:
        indexing runs on this environment's worker with this environment's models, so nothing of the
        source's vector store is needed. A document that cannot be added is reported and skipped; the
        knowledge base itself still lands, so the apps referencing it point at it.
        """
        document = json.loads(self._reader.read_resource(resource))
        account = self._require_account()
        technique = document.get("indexing_technique") or None
        retrieval = None
        if isinstance(document.get("retrieval_model"), dict):
            try:
                retrieval = RetrievalModel.model_validate(document["retrieval_model"])
            except ValueError:
                self._log(
                    MigrationLogLevel.WARNING,
                    f"知识库「{resource.name}」的检索设置无法识别，使用默认设置",
                    resource.key,
                )
        with session_factory.create_session() as session:
            taken = set(session.scalars(select(Dataset.name).where(Dataset.tenant_id == self._tenant_id)))
        wanted = str(document.get("name") or resource.name)[:_DATASET_NAME_MAX]
        name = (
            _free_name(wanted, taken, _DATASET_NAME_MAX, _COPY_SUFFIX)
            if strategy == COPY or wanted in taken
            else wanted
        )
        context = RequestContext(
            request_id=self._task_id,
            trace_id=None,
            account_id=account.id,
            active_workspace_id=self._tenant_id,
        )
        knowledge = application_services().knowledge
        dataset = knowledge.datasets.create_dataset_with_requested_permission(
            context,
            values={
                "name": name,
                "description": document.get("description"),
                "indexing_technique": technique,
                "permission": document.get("permission"),
                "embedding_model_provider": document.get("embedding_model_provider"),
                "embedding_model": document.get("embedding_model"),
                "retrieval_model": retrieval.model_dump() if retrieval else None,
                "summary_index_setting": document.get("summary_index_setting"),
            },
        )
        target_id = str(dataset["id"])
        self._map_reference(resource, target_id, name)

        added, failed = 0, []
        for entry in document.get("documents") or []:
            title = str(entry.get("name") or "")
            try:
                file_id = self._upload(entry.get("file") or {}, "upload_file")
                if file_id is None:
                    raise ValueError("迁移包里缺少该文档的原文件")
                rule = entry.get("process_rule")
                config = KnowledgeConfig(
                    indexing_technique=technique or "high_quality",
                    data_source=DataSource(
                        info_list=InfoList(data_source_type="upload_file", file_info_list=FileInfo(file_ids=[file_id]))
                    ),
                    process_rule=ProcessRule.model_validate(rule)
                    if isinstance(rule, dict)
                    else ProcessRule(mode="automatic"),
                    retrieval_model=retrieval,
                    doc_form=entry.get("doc_form") or "text_model",
                    doc_language=entry.get("doc_language") or document.get("doc_language") or "Chinese Simplified",
                    embedding_model=document.get("embedding_model") or None,
                    embedding_model_provider=document.get("embedding_model_provider") or None,
                )
                knowledge.documents.create_documents(context, dataset_id=target_id, settings=config.model_dump())
                added += 1
            except Exception as exc:
                logger.warning("resource migration: adding document %s to %s failed", title, target_id, exc_info=True)
                failed.append(f"{title}（{exc}）")
        self._log(
            MigrationLogLevel.INFO,
            f"知识库「{name}」已上传 {added} 个文档，正在后台切片、建立索引，完成后即可检索",
            resource.key,
        )
        if failed:
            self._log(
                MigrationLogLevel.WARNING,
                f"知识库「{name}」有 {len(failed)} 个文档未能添加：{'；'.join(failed)}。可在知识库中重新上传",
                resource.key,
            )
        return (COPIED if strategy == COPY else CREATED), target_id, name

    # -- model credentials ------------------------------------------------------------------------

    def _import_model_credential(
        self, resource: PackageResource, match: Match | None, strategy: str
    ) -> tuple[str, str, str]:
        """A model provider's or a custom model's credential, through upstream's own service.

        Upstream validates every credential it saves by calling the model once, so a credential
        lands only when this environment has the provider's plugin and reaches the model service --
        exactly what the console would accept. Nothing references a model credential by id (models
        run with the current one), so there is nothing to rewrite afterwards.
        """
        meta = resource.meta
        provider = str(meta.get("provider") or "")
        label = model_provider_label(provider)
        model = str(meta.get("model") or "")
        kind = model_type_of(str(meta.get("model_type") or ""))
        custom_model = meta.get("scope") == "model"
        if custom_model and (not model or kind is None):
            raise ValueError("迁移包里的模型凭据缺少模型名或模型类型")
        document = json.loads(self._reader.read_resource(resource)) if resource.path is not None else {}
        values: dict[str, Any] = dict(document.get("credentials") or {})
        typed = (self._options.settings.get(resource.key) or {}).get("credentials") or {}
        for name, value in typed.items():
            if isinstance(value, str) and value.strip():
                values[str(name)] = value
        missing = [name for name in meta.get("missing_secrets") or [] if not values.get(name)]
        service = ModelProviderService()

        try:
            if strategy == OVERWRITE and match is not None:
                # What the package lacks stays as the target has it: upstream reads the hidden marker
                # as "keep the stored value" when validating against an existing credential.
                for name in missing:
                    values[name] = HIDDEN_VALUE
                if custom_model and kind is not None:
                    service.update_model_credential(
                        tenant_id=self._tenant_id,
                        provider=provider,
                        model_type=kind.value,
                        model=model,
                        credentials=values,
                        credential_id=match.target_id,
                        credential_name=match.target_name,
                    )
                else:
                    service.update_provider_credential(
                        tenant_id=self._tenant_id,
                        provider=provider,
                        credentials=values,
                        credential_id=match.target_id,
                        credential_name=match.target_name,
                    )
                self._map_reference(resource, match.target_id, match.target_name)
                return OVERWRITTEN, match.target_id, match.target_name

            if missing:
                raise ValueError(
                    f"迁移包不含 {'、'.join(missing)} 的值（导出时未包含密钥）：请在导入计划里填写后重新导入，"
                    "或导入后在「设置 → 模型供应商」中配置"
                )
            wanted = str(meta.get("credential_name") or "")
            taken = self._model_credential_names(provider, model if custom_model else None, kind)
            name = _free_name(wanted, taken, 255, "-copy") if wanted and wanted in taken else wanted
            if custom_model and kind is not None:
                target_id = service.create_model_credential(
                    tenant_id=self._tenant_id,
                    provider=provider,
                    model_type=kind.value,
                    model=model,
                    credentials=values,
                    credential_name=name or None,
                )
            else:
                target_id = service.create_provider_credential(
                    tenant_id=self._tenant_id, provider=provider, credentials=values, credential_name=name or None
                )
        except ProviderNotFoundError as exc:
            raise ValueError(
                f"本环境没有模型供应商「{label}」：内网无法从插件市场安装，请先在「插件」中上传安装后重新导入"
            ) from exc
        with session_factory.create_session() as session:
            row_name = session.scalar(
                select(ProviderModelCredential.credential_name).where(ProviderModelCredential.id == target_id)
                if custom_model
                else select(ProviderCredential.credential_name).where(ProviderCredential.id == target_id)
            )
        target_name = str(row_name or name or resource.name)
        self._map_reference(resource, target_id, target_name)
        return (COPIED if strategy == COPY else CREATED), target_id, target_name

    def _model_credential_names(self, provider: str, model: str | None, kind: ModelType | None) -> set[str]:
        aliases = model_provider_aliases(provider)
        with session_factory.create_session() as session:
            if model is None:
                return set(
                    session.scalars(
                        select(ProviderCredential.credential_name).where(
                            ProviderCredential.tenant_id == self._tenant_id,
                            ProviderCredential.provider_name.in_(aliases),
                        )
                    )
                )
            if kind is None:
                return set()
            return set(
                session.scalars(
                    select(ProviderModelCredential.credential_name).where(
                        ProviderModelCredential.tenant_id == self._tenant_id,
                        ProviderModelCredential.provider_name.in_(aliases),
                        ProviderModelCredential.model_name == model,
                        ProviderModelCredential.model_type.in_(model_type_literals(kind)),
                    )
                )
            )

    def _credential_exists(self, credential_id: str) -> bool:
        if credential_id in self._known_credentials:
            return True
        if not is_uuid(credential_id):
            return False
        with session_factory.create_session() as session:
            found = session.scalar(
                select(BuiltinToolProvider.id).where(
                    BuiltinToolProvider.tenant_id == self._tenant_id, BuiltinToolProvider.id == credential_id
                )
            )
        if found:
            self._known_credentials.add(credential_id)
        return found is not None

    def _credential_for(self, provider: str, source_id: str | None) -> tuple[str, str] | None:
        """``agent_wiring.CredentialLookup`` over this workspace and what this import mapped."""
        key = (provider, source_id)
        if key not in self._credential_lookups:
            with session_factory.create_session() as session:
                if source_id is not None:
                    target_id = self._remap.credential_ids.get(source_id)
                    row = (
                        find_tool_credential(
                            session, tenant_id=self._tenant_id, provider=provider, credential_id=target_id
                        )
                        if target_id
                        else None
                    )
                else:
                    row = find_tool_credential(
                        session, tenant_id=self._tenant_id, provider=provider, credential_id=None
                    )
                credential_type = getattr(row.credential_type, "value", row.credential_type) if row else None
                self._credential_lookups[key] = (
                    (row.id, str(credential_type))
                    if row is not None and credential_type in (CredentialType.API_KEY, CredentialType.OAUTH2)
                    else None
                )
        return self._credential_lookups[key]

    def _wire_packages(self, resource: PackageResource, data: dict[str, Any], *, pinned_only: bool) -> None:
        """Run ``agent_wiring`` over every Agent package of ``data``; see the module for the two passes."""
        extras_by_ref = resource.meta.get("agent_souls") or {}
        for package_ref, soul in package_souls(data):
            self._wire_soul(resource, soul, extras_by_ref.get(package_ref) or {}, pinned_only=pinned_only)

    def _wire_soul(
        self, resource: PackageResource, soul: dict[str, Any], extras: dict[str, Any], *, pinned_only: bool
    ) -> None:
        wiring = self._wiring.setdefault(resource.key, Wiring())
        if pinned_only:
            wiring.secrets |= restore_secrets(soul, extras)
        wiring.providers |= bind_tool_credentials(soul, extras, self._credential_for, pinned_only=pinned_only)
        wiring.providers |= provider_authorised(soul)

    # -- apps -------------------------------------------------------------------------------------

    def _prepared_dsl(self, resource: PackageResource) -> dict[str, Any]:
        data = yaml.safe_load(self._reader.read_resource(resource).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("DSL 内容不是合法的映射")
        refs_module.rewrite(
            data,
            self._remap,
            decrypt_dataset_id=lambda value: AppDslService.decrypt_dataset_id(value, self._source_tenant_id),
            credential_exists=self._credential_exists,
        )
        for package in (data.get("agent_packages") or {}).values():
            for skill in (package or {}).get("workspace_skills") or []:
                if isinstance(skill, dict) and skill.get("name") in self._skill_names:
                    skill["name"] = self._skill_names[skill["name"]]
        # What the package itself pins goes in now; defaults only once the target's own wiring
        # has had its say (``_overwrite_agent``), or straight away where there is none.
        self._wire_packages(resource, data, pinned_only=True)
        return data

    def _import_dsl(self, data: dict[str, Any], *, app_id: str | None, name: str | None, keep_id: str | None):
        with session_factory.create_session() as session:
            service = AppDslService(session)
            result = service.import_app(
                account=self._require_account(),
                import_mode="yaml-content",
                yaml_content=yaml.dump(data, allow_unicode=True),
                name=name,
                app_id=app_id,
                import_app_id=keep_id,
            )
            if result.status == ImportStatus.PENDING:
                # A DSL from another major version. The person already confirmed the import as a
                # whole; upstream's own confirmation step migrates the document the same way.
                result = service.confirm_import(import_id=result.id, account=self._require_account())
            if result.status == ImportStatus.FAILED or not result.app_id:
                session.rollback()
                raise ValueError(result.error or "DSL 导入失败")
            session.commit()
        return result

    def _log_dsl_warnings(self, resource: PackageResource, warnings: list[Any]) -> None:
        wiring = self._wiring.get(resource.key) or Wiring()
        for warning in warnings:
            code = getattr(warning, "code", "")
            details = getattr(warning, "details", None) or {}
            # Upstream warns that every agent file is missing, every tool needs authorising and
            # every secret must be configured. What this import put back -- files below, tool
            # credentials and secrets in ``agent_wiring`` -- would be contradicted by repeating it.
            if code in ("agent_skill_omitted", "agent_file_omitted"):
                continue
            if code == "agent_tool_authorization_required" and details.get("provider") in wiring.providers:
                continue
            if code == "agent_secret_required" and details.get("name") in wiring.secrets:
                continue
            self._log(
                MigrationLogLevel.WARNING, f"{resource.name}：{getattr(warning, 'message', warning)}", resource.key
            )

    def _free_app_id(self, app_id: str | None) -> str | None:
        if not app_id:
            return None
        with session_factory.create_session() as session:
            return None if session.get(App, app_id) is not None else app_id

    def _import_app(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        data = self._prepared_dsl(resource)
        # A workflow's agent nodes are materialised afresh from their packages even on overwrite,
        # so there is no target wiring to defer to.
        self._wire_packages(resource, data, pinned_only=False)
        app_data = data.get("app") or {}
        mode = AppMode(str(app_data.get("mode") or resource.meta.get("mode") or ""))

        if strategy == OVERWRITE and match is not None:
            if mode in WORKFLOW_MODES:
                self._keep_workflow_wiring(resource, match.target_id, data)
                result = self._import_dsl(data, app_id=match.target_id, name=None, keep_id=None)
                self._log_dsl_warnings(resource, result.warnings)
            else:
                self._overwrite_model_config(resource, match.target_id, data)
            target_id, action = match.target_id, OVERWRITTEN
        else:
            name = f"{app_data.get('name') or resource.name}{_COPY_SUFFIX}" if strategy == COPY else None
            keep_id = self._planned_apps.get(resource.key)
            if keep_id is None and strategy == CREATE:
                keep_id = self._free_app_id(resource.id)
            result = self._import_dsl(data, app_id=None, name=name, keep_id=keep_id)
            self._log_dsl_warnings(resource, result.warnings)
            target_id, action = str(result.app_id), COPIED if strategy == COPY else CREATED

        self._restore_files_for_app(resource, target_id)
        if mode in WORKFLOW_MODES:
            if self._publish and resource.published:
                self._publish_workflow(resource, target_id)
            elif action != OVERWRITTEN and self._backs_a_workflow_tool(resource):
                # A workflow tool runs its app's published version, so without one the tool cannot
                # be created and everything calling it is left broken. A newly created app has no
                # live version to disturb, so it gets a first one even from a draft package.
                self._log(
                    MigrationLogLevel.INFO, f"「{resource.name}」作为工作流工具被引用，为其发布首个版本", resource.key
                )
                self._publish_workflow(resource, target_id)
        with session_factory.create_session() as session:
            target_name = session.scalar(select(App.name).where(App.id == target_id)) or resource.name
        return action, target_id, target_name

    def _backs_a_workflow_tool(self, resource: PackageResource) -> bool:
        return any(
            item.type == ResourceType.WORKFLOW_TOOL and item.meta.get("app_id") == resource.id
            for item in self._manifest.resources
        )

    def _keep_workflow_wiring(self, resource: PackageResource, app_id: str, data: dict[str, Any]) -> None:
        """Keep the target draft's secrets, tool credentials and unmatched knowledge bases (``carryover``)."""
        workflow_data = data.get("workflow")
        if not isinstance(workflow_data, dict):
            return
        with session_factory.create_session() as session:
            draft = session.scalar(
                select(Workflow).where(
                    Workflow.tenant_id == self._tenant_id, Workflow.app_id == app_id, Workflow.version == "draft"
                )
            )
            if draft is None:
                return
            current = dict(draft.to_dict(include_secret=True))
        self._keep_wiring(resource, workflow_data, current)

    def _keep_wiring(self, resource: PackageResource, incoming: dict[str, Any], current: dict[str, Any]) -> None:
        filled = carry_over(incoming, current)
        kept = keep_target_datasets(incoming, current, self._dataset_ids_here())
        if filled:
            self._log(
                MigrationLogLevel.INFO,
                f"「{resource.name}」沿用当前环境的 {filled} 项密钥/凭据配置（迁移包中没有）",
                resource.key,
            )
        if kept:
            self._log(
                MigrationLogLevel.WARNING,
                f"「{resource.name}」引用的知识库在本环境没有同名对应，保留了原有的 {kept} 个知识库引用",
                resource.key,
            )

    def _dataset_ids_here(self) -> set[str]:
        if self._known_dataset_ids is None:
            with session_factory.create_session() as session:
                self._known_dataset_ids = set(
                    session.scalars(select(Dataset.id).where(Dataset.tenant_id == self._tenant_id))
                )
        return self._known_dataset_ids

    def _overwrite_model_config(self, resource: PackageResource, app_id: str, data: dict[str, Any]) -> None:
        """Overwrite a chat, completion or agent-chat app, which upstream's import refuses to do.

        The same thing upstream's model-config endpoint does when someone saves the app: a new
        ``AppModelConfig`` row that the app is pointed at, and the update signal, so dataset joins
        and anything else listening are rebuilt from it.
        """
        model_config = data.get("model_config")
        if not isinstance(model_config, dict):
            raise ValueError("DSL 缺少 model_config")
        account = self._require_account()
        app_data = data.get("app") or {}
        with session_factory.create_session() as session:
            app = session.scalar(select(App).where(App.id == app_id, App.tenant_id == self._tenant_id))
            if app is None:
                raise LookupError("目标应用不存在")
            current = app.app_model_config_with_session(session=session)
            if current is not None:
                annotation_reply = load_annotation_reply_config(session, app.id)
                self._keep_wiring(resource, model_config, dict(current.to_dict(annotation_reply=annotation_reply)))
            config = AppModelConfig(app_id=app.id, created_by=account.id, updated_by=account.id).from_model_config_dict(
                model_config  # type: ignore[arg-type]
            )
            session.add(config)
            session.flush()
            app.app_model_config_id = config.id
            app.name = app_data.get("name") or app.name
            app.description = app_data.get("description") or app.description
            icon_type = app_data.get("icon_type")
            if icon_type in (IconType.EMOJI, IconType.IMAGE, IconType.LINK) and app_data.get("icon"):
                app.icon_type, app.icon = IconType(icon_type), str(app_data["icon"])
            app.icon_background = app_data.get("icon_background") or app.icon_background
            app.updated_by = account.id
            app.updated_at = naive_utc_now()
            session.flush()
            app_model_config_was_updated.send(app, app_model_config=config, session=session)
            session.commit()

    def _publish_workflow(self, resource: PackageResource, app_id: str) -> None:
        try:
            with session_factory.create_session() as session, session.begin():
                app = session.get(App, app_id)
                if app is None:
                    raise LookupError("应用不存在")
                workflow = WorkflowService().publish_workflow(
                    session=session,
                    app_model=app,
                    account=self._require_account(),
                    marked_name=_PUBLISH_NOTE,
                    marked_comment=f"来源：{self._manifest.source.tenant_name or self._source_tenant_id}",
                )
                app.workflow_id = workflow.id
                app.updated_by = self._account_id
                app.updated_at = naive_utc_now()
            self._published_apps.add(app_id)
            self._log(MigrationLogLevel.INFO, f"应用「{resource.name}」已发布", resource.key)
        except Exception as exc:
            logger.warning("resource migration: publishing %s failed", app_id, exc_info=True)
            self._log(MigrationLogLevel.WARNING, f"应用「{resource.name}」已导入但发布失败：{exc}", resource.key)

    # -- workflow tools ---------------------------------------------------------------------------

    def _import_workflow_tool(
        self, resource: PackageResource, match: Match | None, strategy: str
    ) -> tuple[str, str, str]:
        """A workflow tool follows its app.

        The tool is a published face of one app, so whatever happened to the app decides what
        happens to the tool: an app updated or reused here keeps the tool it already has here, now
        brought up to date; an app created or copied here gets a tool of its own. Matching the tool
        by itself would be wrong whenever the app was copied, since the matched tool runs the
        original.
        """
        del strategy
        meta = resource.meta
        app_key = resource_key(ResourceType.APP, str(meta.get("app_id")))
        target_app_id = self._targets.get(app_key)
        if target_app_id is None:
            raise LookupError("它运行的工作流应用没有导入，也没有在本环境找到对应应用")
        app_action = self._outcomes.get(app_key, SKIPPED)
        with session_factory.create_session() as session:
            existing = session.scalar(
                select(WorkflowToolProvider).where(
                    WorkflowToolProvider.tenant_id == self._tenant_id, WorkflowToolProvider.app_id == target_app_id
                )
            )
            app = session.get(App, target_app_id)
            has_published_workflow = app is not None and app.workflow_id is not None
            taken = set(
                session.scalars(
                    select(WorkflowToolProvider.name).where(WorkflowToolProvider.tenant_id == self._tenant_id)
                )
            )
            id_free = session.get(WorkflowToolProvider, resource.id) is None

        parameters = [WorkflowToolParameterConfiguration.model_validate(item) for item in meta.get("parameters") or []]
        icon = meta.get("icon") or {}
        label = str(meta.get("label") or resource.name)
        description = str(meta.get("description") or "")
        privacy_policy = str(meta.get("privacy_policy") or "")
        wanted_name = str(meta.get("tool_name") or resource.name)
        planned = self._planned_tools.get(resource.key)

        if existing is not None:
            if planned is not None and planned[0] != existing.id:
                raise ValueError("执行期间工作流工具发生变化，请重新分析迁移包")
            if app_action == SKIPPED:
                self._map_reference(resource, existing.id, existing.name)
                return SKIPPED, existing.id, existing.label or existing.name
            if target_app_id not in self._published_apps:
                # The app was updated as a draft; the tool keeps serving its live version, so its
                # parameters must keep describing that version until somebody publishes the app.
                self._log(
                    MigrationLogLevel.INFO,
                    f"工作流工具「{existing.label or existing.name}」保持不变：所属应用只更新了草稿，"
                    "发布应用后可在工具设置里同步参数",
                    resource.key,
                )
                self._map_reference(resource, existing.id, existing.name)
                return SKIPPED, existing.id, existing.label or existing.name
            name = (
                planned[1]
                if planned
                else (wanted_name if wanted_name == existing.name or wanted_name not in taken else existing.name)
            )
            WorkflowToolManageService.update_workflow_tool(
                user_id=self._account_id,
                tenant_id=self._tenant_id,
                workflow_tool_id=existing.id,
                name=name,
                label=label,
                icon=icon,
                description=description,
                parameters=parameters,
                privacy_policy=privacy_policy,
            )
            self._map_reference(resource, existing.id, name)
            return OVERWRITTEN, existing.id, label

        if not has_published_workflow:
            raise ValueError("目标应用还没有发布版本，无法创建工作流工具；请发布应用后在工具页手动创建")
        name = planned[1] if planned else wanted_name
        if planned is None:
            index = 2
            while name in taken:
                name = f"{wanted_name}_{index}"
                index += 1
        WorkflowToolManageService.create_workflow_tool(
            user_id=self._account_id,
            tenant_id=self._tenant_id,
            workflow_app_id=target_app_id,
            name=name,
            label=label,
            icon=icon,
            description=description,
            parameters=parameters,
            privacy_policy=privacy_policy,
            import_id=planned[0] if planned else (resource.id if id_free else ""),
        )
        with session_factory.create_session() as session:
            target_id = session.scalar(
                select(WorkflowToolProvider.id).where(
                    WorkflowToolProvider.tenant_id == self._tenant_id, WorkflowToolProvider.app_id == target_app_id
                )
            )
        if target_id is None:
            raise LookupError("工作流工具创建后未找到")
        if name != wanted_name:
            self._log(MigrationLogLevel.WARNING, f"工具名 {wanted_name} 已被占用，新工具命名为 {name}", resource.key)
        self._map_reference(resource, target_id, name)
        return (COPIED if app_action == COPIED else CREATED), target_id, label

    # -- agents -----------------------------------------------------------------------------------

    def _import_agent(self, resource: PackageResource, match: Match | None, strategy: str) -> tuple[str, str, str]:
        data = self._prepared_dsl(resource)
        if strategy == OVERWRITE and match is not None:
            agent_id = match.target_id
            self._overwrite_agent(resource, agent_id, data)
            action = OVERWRITTEN
        else:
            self._wire_packages(resource, data, pinned_only=False)
            app_data = data.get("app") or {}
            name = f"{app_data.get('name') or resource.name}{_COPY_SUFFIX}" if strategy == COPY else None
            keep_id = self._free_app_id(resource.meta.get("app_id")) if strategy == CREATE else None
            result = self._import_dsl(data, app_id=None, name=name, keep_id=keep_id)
            self._log_dsl_warnings(resource, result.warnings)
            with session_factory.create_session() as session:
                found = session.scalar(
                    select(Agent.id).where(
                        Agent.tenant_id == self._tenant_id,
                        Agent.app_id == result.app_id,
                        Agent.scope == AgentScope.ROSTER,
                        Agent.status == AgentStatus.ACTIVE,
                    )
                )
            if found is None:
                raise LookupError("智能体应用已导入，但未找到对应的智能体")
            agent_id = found
            self._restore_files_for_agents(resource, [agent_id])
            action = COPIED if strategy == COPY else CREATED

        if self._publish and resource.published:
            self._publish_agent(resource, agent_id)
        with session_factory.create_session() as session:
            target_name = session.scalar(select(Agent.name).where(Agent.id == agent_id)) or resource.name
        return action, agent_id, target_name

    def _current_soul(self, session: Any, agent: Agent) -> dict[str, Any] | None:
        """What the agent runs on now: its shared draft, or the active version when there is none."""
        draft = session.scalar(
            select(AgentConfigDraft).where(
                AgentConfigDraft.tenant_id == self._tenant_id,
                AgentConfigDraft.agent_id == agent.id,
                AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT,
                AgentConfigDraft.draft_owner_key == "",
            )
        )
        if draft is not None:
            return draft.config_snapshot_dict
        if agent.active_config_snapshot_id:
            snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
            if snapshot is not None:
                return snapshot.config_snapshot_dict
        return None

    def _overwrite_agent(self, resource: PackageResource, agent_id: str, data: dict[str, Any]) -> None:
        """Put the packaged Soul into the agent's shared draft, the way saving the composer does."""
        package_ref = (data.get("agent") or {}).get("package_ref")
        raw_package = (data.get("agent_packages") or {}).get(package_ref)
        if not isinstance(raw_package, dict):
            raise ValueError("DSL 缺少智能体配置包")
        package = AgentPackage.model_validate(raw_package)
        account = self._require_account()
        with session_factory.create_session() as session:
            agent = session.scalar(select(Agent).where(Agent.id == agent_id, Agent.tenant_id == self._tenant_id))
            if agent is None:
                raise LookupError("目标智能体不存在")
            soul, warnings = AgentDslService(session).resolve_package_soul(
                tenant_id=self._tenant_id, package=package, package_path="agent"
            )
            soul_data = soul.model_dump(mode="json")
            self._restore_files_in_soul(resource, soul_data)
            current_soul = self._current_soul(session, agent)
            if current_soul is not None:
                self._keep_wiring(resource, soul_data, current_soul)
            extras = (resource.meta.get("agent_souls") or {}).get(str(package_ref)) or {}
            self._wire_soul(resource, soul_data, extras, pinned_only=False)
            self._log_dsl_warnings(resource, warnings)
            AgentComposerService.save_agent_composer(
                session=session,
                tenant_id=self._tenant_id,
                agent_id=agent_id,
                account_id=account.id,
                payload=ComposerSavePayload(
                    variant=ComposerVariant.AGENT_APP,
                    agent_soul=AgentSoulConfig.model_validate(soul_data),
                    save_strategy=ComposerSaveStrategy.SAVE_TO_CURRENT_VERSION,
                ),
            )
            metadata = package.metadata
            agent.description = metadata.description
            agent.role = metadata.role
            agent.icon = metadata.icon
            agent.icon_background = metadata.icon_background
            agent.updated_by = account.id
            app = session.get(App, agent.app_id) if agent.app_id else None
            if app is not None:
                app.description = metadata.description or app.description
                app.updated_by = account.id
            skill_ids: list[str] = []
            for workspace_skill in sorted(package.workspace_skills, key=lambda item: item.priority):
                skill_id = session.scalar(
                    select(Skill.id).where(Skill.tenant_id == self._tenant_id, Skill.name == workspace_skill.name)
                )
                if skill_id is None:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"{resource.name}：本环境没有技能「{workspace_skill.name}」，该绑定已略过",
                        resource.key,
                    )
                else:
                    skill_ids.append(skill_id)
            SkillManagementService(session=session).replace_agent_bindings(
                tenant_id=self._tenant_id, user_id=account.id, agent_id=agent_id, skill_ids=skill_ids
            )
            session.commit()

    def _publish_agent(self, resource: PackageResource, agent_id: str) -> None:
        try:
            with session_factory.create_session() as session:
                AgentComposerService.publish_agent_app_draft(
                    session=session,
                    tenant_id=self._tenant_id,
                    agent_id=agent_id,
                    account_id=self._account_id,
                    version_note=_PUBLISH_NOTE,
                )
                session.commit()
            self._log(MigrationLogLevel.INFO, f"智能体「{resource.name}」已发布", resource.key)
        except Exception as exc:
            logger.warning("resource migration: publishing agent %s failed", agent_id, exc_info=True)
            self._log(MigrationLogLevel.WARNING, f"智能体「{resource.name}」已导入但发布失败：{exc}", resource.key)

    # -- agent files ------------------------------------------------------------------------------

    def _restore_files_for_app(self, resource: PackageResource, app_id: str) -> None:
        """Agent nodes in an imported workflow are agents of their own; patch each one's files."""
        if not resource.meta.get("files"):
            return
        with session_factory.create_session() as session:
            agent_ids = list(
                session.scalars(
                    select(Agent.id).where(
                        Agent.tenant_id == self._tenant_id,
                        Agent.app_id == app_id,
                        Agent.scope == AgentScope.WORKFLOW_ONLY,
                        Agent.status == AgentStatus.ACTIVE,
                    )
                )
            )
        self._restore_files_for_agents(resource, agent_ids)

    def _restore_files_for_agents(self, resource: PackageResource, agent_ids: list[str]) -> None:
        if not resource.meta.get("files") or not agent_ids:
            return
        restored = 0
        with session_factory.create_session() as session:
            rows: list[Any] = list(
                session.scalars(
                    select(AgentConfigDraft).where(
                        AgentConfigDraft.tenant_id == self._tenant_id, AgentConfigDraft.agent_id.in_(agent_ids)
                    )
                )
            )
            snapshot_ids = [
                snapshot_id
                for snapshot_id in session.scalars(
                    select(Agent.active_config_snapshot_id).where(Agent.id.in_(agent_ids))
                )
                if snapshot_id
            ]
            if snapshot_ids:
                rows += list(
                    session.scalars(select(AgentConfigSnapshot).where(AgentConfigSnapshot.id.in_(snapshot_ids)))
                )
            for row in rows:
                soul = copy.deepcopy(row.config_snapshot_dict)
                count = self._restore_files_in_soul(resource, soul)
                if count:
                    row.config_snapshot = AgentSoulConfig.model_validate(soul)
                    restored += count
            session.commit()
        if restored:
            self._log(MigrationLogLevel.INFO, f"{resource.name}：已恢复 {restored} 处智能体附件", resource.key)

    def _restore_files_in_soul(self, resource: PackageResource, soul: dict[str, Any]) -> int:
        """Point every missing ``config_skills`` / ``config_files`` entry at an uploaded copy."""
        packaged = resource.meta.get("files") or []
        restored = 0
        for section in ("config_skills", "config_files"):
            for item in soul.get(section) or []:
                if not isinstance(item, dict) or (item.get("file_id") and not item.get("is_missing")):
                    continue
                entry = next(
                    (
                        candidate
                        for candidate in packaged
                        if candidate.get("section") == section
                        and candidate.get("name") == item.get("name")
                        and (not item.get("hash") or candidate.get("hash") == item.get("hash"))
                    ),
                    None,
                )
                if entry is None:
                    continue
                file_kind = str(entry.get("file_kind") or "tool_file")
                file_id = self._upload(entry, file_kind)
                if file_id is None:
                    continue
                item["file_id"], item["is_missing"] = file_id, False
                if "file_kind" in item or section == "config_files":
                    item["file_kind"] = file_kind
                restored += 1
        return restored

    def _upload(self, entry: dict[str, Any], file_kind: str) -> str | None:
        digest = str(entry.get("sha256") or "")
        cached = self._uploaded_files.get((digest, file_kind))
        if cached:
            return cached
        content = self._reader.read_file(digest)
        if content is None:
            return None
        name = str(entry.get("name") or digest)
        mime_type = str(entry.get("mime_type") or "application/octet-stream")
        if file_kind == "upload_file":
            upload = FileService(session_factory.get_session_maker()).upload_file(
                filename=name,
                content=content,
                mimetype=mime_type,
                user=self._require_account(),
                tenant_id=self._tenant_id,
            )
            file_id = upload.id
        else:
            tool_file = ToolFileManager().create_file_by_raw(
                user_id=self._account_id,
                tenant_id=self._tenant_id,
                conversation_id=None,
                file_binary=content,
                mimetype=mime_type,
                filename=name,
            )
            file_id = tool_file.id
        self._uploaded_files[(digest, file_kind)] = file_id
        return file_id

    def _require_account(self) -> Account:
        if self._account is None:
            self._account = self._load_account()
        return self._account


def _free_name(base: str, taken: set[str], limit: int, suffix: str) -> str:
    for index in range(1, 1000):
        tail = suffix if index == 1 else f"{suffix}{index}"
        candidate = f"{base[: max(limit - len(tail), 1)]}{tail}"
        if candidate not in taken:
            return candidate
    raise ValueError("无法生成不重复的名称")


def _mcp_icon(raw: Any) -> tuple[str, str, str]:
    """``(icon, icon_type, icon_background)`` as ``MCPToolManageService`` takes them, from the stored icon."""
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("content"):
            return str(data["content"]), "emoji", str(data.get("background") or "")
    return str(raw or ""), "image", ""


def _identity_mode(value: Any) -> IdentityMode:
    """The package's identity forwarding, gated on the Enterprise edition as the console gates it."""
    try:
        mode = IdentityMode(str(value or IdentityMode.OFF))
    except ValueError:
        return IdentityMode.OFF
    if mode != IdentityMode.OFF and dify_config.DEPLOYMENT_EDITION != DeploymentEdition.ENTERPRISE:
        return IdentityMode.OFF
    return mode


_ACTION_LABELS = {
    CREATED: "已新建",
    OVERWRITTEN: "已覆盖",
    COPIED: "已另存为副本",
    SKIPPED: "已沿用本环境的",
    FAILED: "失败",
}

__all__ = [
    "AUTO",
    "ImportAbortedError",
    "ImportOptions",
    "ImportOutcome",
    "Importer",
    "ResourceOutcome",
    "dependency_order",
]
