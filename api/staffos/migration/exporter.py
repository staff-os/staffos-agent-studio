"""Building a package from this workspace.

Each resource is exported through the upstream path that already exists for it, so this module
stays a coordinator rather than a second implementation of anyone's export:

* apps -- ``AppDslService.export_dsl``, with the published workflow id when the published state
  is what was asked for. With secrets, app and agent Service API keys are separate attachments;
* agents -- the same, for the draft; for the published state the DSL is assembled here from the
  active snapshot, because ``export_dsl`` always prefers the shared draft (see ``_agent_dsl``);
* skills -- the published archive (``pull_published_archive``) or the draft built into one;
* API tools -- the provider as ``ToolManager`` reads it, credentials only when asked for;
* workflow tools -- their manifest entry, nothing else;
* MCP servers -- identifier, settings and the cached tool list; the URL, headers and a manually
  configured OAuth client only when secrets are asked for, since hosted MCP URLs often embed a key
  (upstream encrypts the URL for that reason). OAuth tokens never travel: they belong to one
  environment's redirect and one person's grant;
* tool credentials -- which provider and which named credential, always; the decrypted values only
  with secrets.

What upstream's export deliberately leaves out is added back here, because the target of a
migration is another environment of the same deployment rather than a stranger: the files an
agent carries in its own config (``config_skills`` / ``config_files``), which upstream replaces
with ``is_missing`` placeholders; which credential each Agent tool ran with, and -- with secrets --
the Agent's secret values (``agent_wiring``); and the skills, tools, MCP servers, credentials and
apps the resource needs, which upstream assumes the importer already has.

A resource that fails to export is logged and left out; the rest of the package is still built.
The caller decides whether a missing piece makes the task partial or failed.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs import dify_config
from constants.dsl_version import CURRENT_APP_DSL_VERSION
from core.db.session_factory import session_factory
from core.helper import encrypter
from core.plugin.impl.model_runtime_factory import create_plugin_provider_manager
from core.tools.tool_manager import ToolManager
from extensions.ext_storage import storage
from graphon.model_runtime.utils.encoders import jsonable_encoder
from libs.datetime_utils import naive_utc_now
from models.account import Tenant
from models.agent import Agent
from models.agent_config_entities import AgentSoulConfig
from models.dataset import Dataset, DatasetProcessRule, Document
from models.model import App, IconType, UploadFile
from models.provider import ProviderCredential, ProviderModelCredential
from models.skill import Skill, SkillDraftFile
from models.tools import BuiltinToolProvider, MCPToolProvider, ToolFile, WorkflowToolProvider
from services.agent.dsl_entities import make_portable_agent_package
from services.agent.dsl_service import AgentDslService
from services.app_dsl_service import AppDslService
from services.plugin.dependencies_analysis import DependenciesAnalysisService
from services.skill_management_service import SkillManagementService
from services.tools.builtin_tools_manage_service import BuiltinToolManageService

from . import refs as refs_module
from .agent_wiring import package_refs_by_node, soul_extras
from .app_api_keys import export_app_api_keys
from .catalog import SourceCatalog, SourceNode
from .models import MigrationLogLevel, MigrationResourceMap
from .package import (
    ExportVersion,
    ExternalRef,
    ExternalRefs,
    Manifest,
    PackageOptions,
    PackageResource,
    PackageSource,
    PackageWriter,
    ResourceOrigin,
    ResourceType,
    resource_key,
)

logger = logging.getLogger(__name__)

LogFn = Callable[[MigrationLogLevel, str, str | None], None]

#: Credential keys an API tool provider may hold that are not secret: which auth scheme, and
#: where the key goes. Everything else under ``credentials`` is treated as a secret.
_API_TOOL_PUBLIC_CREDENTIAL_KEYS = ("auth_type", "api_key_header", "api_key_header_prefix", "api_key_query_param")


@dataclass
class ExportResult:
    payload: bytes
    manifest: Manifest
    failed: list[str] = field(default_factory=list)
    plan: dict[str, Any] = field(default_factory=dict)


class Exporter:
    def __init__(
        self,
        *,
        tenant_id: str,
        version: ExportVersion,
        include_secrets: bool,
        log: LogFn,
        progress: Callable[[int], None] | None = None,
        include_datasets: bool = False,
    ) -> None:
        self._tenant_id = tenant_id
        self._version = version
        self._include_secrets = include_secrets
        self._include_datasets = include_datasets
        self._log = log
        self._progress = progress or (lambda _value: None)

    def export(self, selected: Iterable[str], *, exported_by: str = "", cascade: bool = True) -> ExportResult:
        """Export ``selected`` and, with ``cascade``, everything it depends on.

        ``cascade=False`` is the pre-import backup: it captures exactly the resources about to be
        overwritten, and their dependencies stay out because the import is not touching them.
        """
        with session_factory.create_session() as session:
            catalog = SourceCatalog(
                session, tenant_id=self._tenant_id, version=self._version, include_datasets=self._include_datasets
            )
            selected_keys = list(dict.fromkeys(selected))
            if cascade:
                resolution = catalog.resolve(selected_keys)
                nodes = list(resolution.nodes.values())
                for key, referenced_by in resolution.missing.items():
                    if referenced_by:
                        self._log(
                            MigrationLogLevel.WARNING,
                            f"{', '.join(referenced_by)} 引用的 {key} 已不存在，无法一并导出",
                            referenced_by[0],
                        )
                    else:
                        self._log(MigrationLogLevel.ERROR, f"所选资源 {key} 不存在或已删除", key)
                datasets = resolution.datasets
                mcp_providers = resolution.mcp_providers
                plan = resolution.to_dict()
            else:
                nodes = [node for key in selected_keys if (node := catalog.node(key)) is not None]
                datasets, mcp_providers, plan = {}, {}, {"selected": selected_keys}

            tenant = session.get(Tenant, self._tenant_id)
            manifest = Manifest(
                source=PackageSource(
                    tenant_id=self._tenant_id,
                    tenant_name=tenant.name if tenant else "",
                    exported_by=exported_by,
                    exported_at=naive_utc_now(),
                    console_url=dify_config.CONSOLE_WEB_URL or "",
                    app_version=dify_config.project.version,
                ),
                options=PackageOptions(
                    version=self._version,
                    include_secrets=self._include_secrets,
                    include_datasets=self._include_datasets,
                ),
                external_refs=ExternalRefs(
                    datasets=[ExternalRef.model_validate(item) for item in datasets.values()],
                    mcp_providers=[ExternalRef.model_validate(item) for item in mcp_providers.values()],
                ),
            )
            writer = PackageWriter(manifest)
            plugins: dict[str, dict[str, Any]] = {}
            failed: list[str] = []
            self._log(MigrationLogLevel.INFO, f"共 {len(nodes)} 个资源待导出（所选 {len(selected_keys)} 个）", None)

            for index, node in enumerate(nodes, start=1):
                try:
                    self._export_node(
                        session, catalog, writer, node, selected=node.key in selected_keys, plugins=plugins
                    )
                    for warning in node.warnings:
                        self._log(MigrationLogLevel.WARNING, f"{node.name}：{warning}", node.key)
                    self._log(MigrationLogLevel.INFO, f"已导出 {_type_label(node.type)}「{node.name}」", node.key)
                except Exception as exc:
                    logger.exception("resource migration: exporting %s failed", node.key)
                    failed.append(node.key)
                    self._log(
                        MigrationLogLevel.ERROR, f"导出 {_type_label(node.type)}「{node.name}」失败：{exc}", node.key
                    )
                    session.rollback()
                self._progress(int(index * 90 / max(len(nodes), 1)))

            manifest.external_refs.plugins = list(plugins.values())
            for dataset in manifest.external_refs.datasets:
                self._log(
                    MigrationLogLevel.WARNING,
                    f"知识库「{dataset.name or dataset.id}」不随包迁移，导入时将按名称关联目标环境的同名知识库",
                    dataset.referenced_by[0] if dataset.referenced_by else None,
                )
            for item in manifest.resources:
                if item.meta.get("credentials_included") is not False:
                    continue
                if item.type == ResourceType.MCP:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"MCP 服务「{item.name}」的地址与请求头属于密钥，未随包导出；"
                        "导入时可在导入计划里填写，或导出时勾选「包含密钥」",
                        item.key,
                    )
                elif item.type == ResourceType.MODEL_CREDENTIAL:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"模型凭据「{item.name}」的密钥字段（{'、'.join(item.meta.get('missing_secrets') or [])}）"
                        "未随包导出；导入时可在导入计划里填写，或导出时勾选「包含密钥」",
                        item.key,
                    )
                elif item.type == ResourceType.TOOL_CREDENTIAL:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"工具凭据「{item.name}」的值未随包导出；目标环境没有该工具的授权时，需导入后重新授权",
                        item.key,
                    )
                elif item.type == ResourceType.API_TOOL and item.meta.get("missing_secrets"):
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"自定义工具「{item.name}」的鉴权密钥（{'、'.join(item.meta['missing_secrets'])}）"
                        "未随包导出；导入时可在导入计划里填写，或导出时勾选「包含密钥」",
                        item.key,
                    )
            payload = writer.build()
        return ExportResult(payload=payload, manifest=manifest, failed=failed, plan=plan)

    def _origin(self, session: Session, catalog: SourceCatalog, node: SourceNode) -> ResourceOrigin:
        """The resource's first environment: the one recorded when it was imported here, if it was.

        A record of an import from this very workspace whose source is still here is a copy made
        next to it -- imports before revision ``3f8d2b6c9a17`` recorded those too -- and a copy is
        an object of its own. One whose source is gone restored it, and carries its identity on.
        """
        row = session.scalar(
            select(MigrationResourceMap)
            .where(
                MigrationResourceMap.tenant_id == self._tenant_id,
                MigrationResourceMap.resource_type == node.type.value,
                MigrationResourceMap.target_id == node.id,
            )
            .order_by(MigrationResourceMap.updated_at.desc())
            .limit(1)
        )
        if row is None or (
            row.source_tenant_id == self._tenant_id
            and row.source_id != node.id
            and catalog.node(resource_key(node.type, row.source_id)) is not None
        ):
            return ResourceOrigin(tenant_id=self._tenant_id, id=node.id)
        return ResourceOrigin(tenant_id=row.origin_tenant_id or row.source_tenant_id, id=row.origin_id or row.source_id)

    # -- per type ---------------------------------------------------------------------------------

    def _export_node(
        self,
        session: Session,
        catalog: SourceCatalog,
        writer: PackageWriter,
        node: SourceNode,
        *,
        selected: bool,
        plugins: dict[str, dict[str, Any]],
    ) -> None:
        resource = PackageResource(
            key=node.key,
            type=node.type,
            id=node.id,
            name=node.name,
            origin=self._origin(session, catalog, node),
            selected=selected,
            published=node.published,
            depends_on=list(node.depends_on),
            meta=dict(node.meta),
        )
        filename: str | None = None
        payload: bytes | None = None
        match node.type:
            case ResourceType.APP | ResourceType.AGENT:
                if node.type == ResourceType.AGENT:
                    agent = self._require(session, Agent, node.id)
                    app = self._require(session, App, str(agent.app_id))
                    text = self._agent_dsl(session, catalog, agent, app)
                else:
                    app = self._require(session, App, node.meta.get("source_app_id") or node.id)
                    workflow_id = node.meta.get("workflow_id") if node.meta.get("exports_published") else None
                    text = AppDslService.export_dsl(
                        app, session=session, include_secret=self._include_secrets, workflow_id=workflow_id
                    )
                    if node.meta.get("source_app_id"):
                        data = yaml.safe_load(text)
                        data["app"]["name"] = node.name
                        text = yaml.safe_dump(data, allow_unicode=True)
                filename, payload = "app.yml", text.encode("utf-8")
                self._collect_plugins(text, plugins)
                resource.meta["files"] = self._export_agent_files(session, writer, node)
                self._add_agent_wiring(resource, node, text)
                if self._include_secrets and not node.meta.get("source_app_id"):
                    resource.app_api_keys_file = export_app_api_keys(session, writer, app)
            case ResourceType.MCP:
                filename, payload = "provider.json", self._mcp_document(session, node, resource)
            case ResourceType.MODEL_CREDENTIAL:
                filename, payload = "credential.json", self._model_credential_document(session, node, resource)
            case ResourceType.DATASET:
                filename, payload = "dataset.json", self._dataset_document(session, writer, node, resource)
            case ResourceType.TOOL_CREDENTIAL:
                row = self._require(session, BuiltinToolProvider, node.id)
                resource.meta["credentials_included"] = False
                if self._include_secrets:
                    controller = ToolManager.get_builtin_provider(row.provider, self._tenant_id)
                    encrypter, _cache = BuiltinToolManageService.create_tool_encrypter(
                        self._tenant_id, row, row.provider, controller
                    )
                    values = dict(encrypter.decrypt(row.credentials))
                    filename = "credential.json"
                    payload = json.dumps({"credentials": values}, ensure_ascii=False, indent=2).encode()
                    resource.meta["credentials_included"] = True
            case ResourceType.SKILL:
                skill = self._require(session, Skill, node.id)
                service = SkillManagementService()
                if self._version == ExportVersion.PUBLISHED and skill.latest_published_version_id:
                    payload = service.pull_published_archive(tenant_id=self._tenant_id, skill_id=skill.id).payload
                    resource.meta["exports_published"] = True
                else:
                    files = list(session.scalars(select(SkillDraftFile).where(SkillDraftFile.skill_id == skill.id)))
                    payload, _manifest = service._build_archive_from_draft(skill=skill, files=files)
                    resource.meta["exports_published"] = False
                resource.meta["tags"] = SkillManagementService._skill_tags_by_id(
                    session, tenant_id=self._tenant_id, skill_ids=[skill.id]
                ).get(skill.id, [])
                filename = "skill.zip"
            case ResourceType.WORKFLOW_TOOL:
                provider = self._require(session, WorkflowToolProvider, node.id)
                resource.meta.update(
                    {
                        "tool_name": provider.name,
                        "label": provider.label,
                        "icon": _json_or(provider.icon, {}),
                        "description": provider.description,
                        "parameters": _json_or(provider.parameter_configuration, []),
                        "privacy_policy": provider.privacy_policy or "",
                    }
                )
            case ResourceType.API_TOOL:
                detail = ToolManager.user_get_api_provider(
                    provider=node.meta["provider_name"], tenant_id=self._tenant_id, mask=False
                )
                credentials = dict(detail.get("credentials") or {})
                if not self._include_secrets:
                    # What is left out, by name, so the import plan can ask for it.
                    resource.meta["missing_secrets"] = sorted(
                        key
                        for key, value in credentials.items()
                        if key not in _API_TOOL_PUBLIC_CREDENTIAL_KEYS and isinstance(value, str) and value
                    )
                    credentials = {
                        key: value for key, value in credentials.items() if key in _API_TOOL_PUBLIC_CREDENTIAL_KEYS
                    }
                resource.meta["credentials_included"] = self._include_secrets
                document = {
                    "name": node.meta["provider_name"],
                    "schema_type": detail.get("schema_type"),
                    "schema": detail.get("schema"),
                    "icon": detail.get("icon"),
                    "credentials": credentials,
                    "privacy_policy": detail.get("privacy_policy") or "",
                    "custom_disclaimer": detail.get("custom_disclaimer") or "",
                    "labels": detail.get("labels") or [],
                }
                filename, payload = "provider.json", json.dumps(document, ensure_ascii=False, indent=2).encode()
        writer.add_resource(resource, filename, payload)

    def _mcp_document(self, session: Session, node: SourceNode, resource: PackageResource) -> bytes:
        provider = self._require(session, MCPToolProvider, node.id)
        entity = provider.to_entity()
        credentials = entity.credentials or {}
        document: dict[str, Any] = {
            "name": provider.name,
            "server_identifier": provider.server_identifier,
            "icon": provider.icon or "",
            "timeout": provider.timeout,
            "sse_read_timeout": provider.sse_read_timeout,
            "identity_mode": provider.identity_mode,
            "tools": provider.tool_dict,
            # Names only, so the target knows which ones to ask for when the values stay behind.
            "header_names": sorted(entity.headers),
        }
        client_info = credentials.get("client_information")
        manual_client = (
            isinstance(client_info, dict)
            and client_info.get("is_dynamic_registration") is False
            and bool(client_info.get("client_id"))
        )
        if self._include_secrets:
            document["server_url"] = entity.decrypt_server_url()
            document["headers"] = dict(entity.decrypt_headers())
            if manual_client:
                # A dynamically registered client is registered for this environment's redirect URL
                # and is no use anywhere else; a manually configured one is the operator's.
                client = entity.retrieve_client_information()
                if client is not None:
                    document["authentication"] = {"client_id": client.client_id, "client_secret": client.client_secret}
        resource.meta.update(
            {
                "credentials_included": self._include_secrets,
                "header_names": document["header_names"],
                "uses_oauth": bool(credentials.get("tokens") or client_info),
            }
        )
        return json.dumps(document, ensure_ascii=False, indent=2).encode()

    def _model_credential_document(self, session: Session, node: SourceNode, resource: PackageResource) -> bytes:
        """A model credential's values: plain fields always, secret fields only with secrets.

        Plain fields -- an endpoint URL, a context size, a deployment name -- are what most intranet
        models (OpenAI-compatible, vLLM, Xinference, ...) are configured with, and are stored in the
        clear upstream too; carrying them means a credential without any key can be recreated as is.
        Which fields are secret is the provider's credential schema's call, not a guess.
        """
        row: ProviderCredential | ProviderModelCredential | None = session.scalar(
            select(ProviderCredential).where(
                ProviderCredential.id == node.id, ProviderCredential.tenant_id == self._tenant_id
            )
        )
        if row is None:
            row = self._require(session, ProviderModelCredential, node.id)
        raw = row.encrypted_config or ""
        # The oldest OpenAI rows hold the bare encrypted key (``validate_provider_credentials``).
        stored: Any = {"openai_api_key": raw} if raw and not raw.startswith("{") else _json_or(raw, {})
        if not isinstance(stored, dict):
            stored = {}
        secrets = self._model_secret_variables(row.provider_name, model_scope=isinstance(row, ProviderModelCredential))
        credentials: dict[str, Any] = {}
        missing: list[str] = []
        for key, value in stored.items():
            is_secret = secrets is None or key in secrets
            if not is_secret:
                credentials[key] = value
                continue
            if value in (None, ""):
                continue
            if not self._include_secrets:
                missing.append(key)
                continue
            try:
                credentials[key] = encrypter.decrypt_token(tenant_id=self._tenant_id, token=str(value))
            except Exception:
                if secrets is not None:
                    raise
                # Schema unknown, so this field was only presumed secret: it was stored in the clear.
                credentials[key] = value
        resource.meta.update(
            {
                # Complete when nothing secret was left behind: a credential without a key travels whole.
                "credentials_included": not missing,
                "missing_secrets": sorted(missing),
            }
        )
        return json.dumps({"credentials": credentials}, ensure_ascii=False, indent=2).encode()

    def _dataset_document(
        self, session: Session, writer: PackageWriter, node: SourceNode, resource: PackageResource
    ) -> bytes:
        """A knowledge base's settings, and each uploaded document with the rule it was split by.

        The original files go into ``files/``: the import uploads them again and lets the target index
        them with its own models, which is how a knowledge base comes to work in another environment.
        Chunks are not copied -- their vectors belong to the source's vector store.
        """
        dataset = self._require(session, Dataset, node.id)
        documents = session.scalars(
            select(Document)
            .where(
                Document.dataset_id == dataset.id,
                Document.tenant_id == self._tenant_id,
                Document.enabled.is_(True),
                Document.archived.is_(False),
            )
            .order_by(Document.position)
        )
        entries: list[dict[str, Any]] = []
        skipped: list[str] = []
        for document in documents:
            upload_id = document.data_source_info_dict.get("upload_file_id")
            upload = (
                session.scalar(
                    select(UploadFile).where(UploadFile.id == upload_id, UploadFile.tenant_id == self._tenant_id)
                )
                if document.data_source_type == "upload_file" and upload_id
                else None
            )
            if upload is None:
                skipped.append(document.name)
                continue
            digest = writer.add_file(
                name=upload.name, payload=storage.load_once(upload.key), mime_type=upload.mime_type
            )
            rule = (
                session.scalar(
                    select(DatasetProcessRule).where(DatasetProcessRule.id == document.dataset_process_rule_id)
                )
                if document.dataset_process_rule_id
                else None
            )
            entries.append(
                {
                    "name": document.name,
                    "file": {"sha256": digest, "name": upload.name, "mime_type": upload.mime_type},
                    "doc_form": getattr(document.doc_form, "value", document.doc_form),
                    "doc_language": document.doc_language,
                    "process_rule": (
                        {"mode": getattr(rule.mode, "value", rule.mode), "rules": _json_or(rule.rules, None)}
                        if rule is not None
                        else None
                    ),
                }
            )
        resource.meta.update({"document_count": len(entries), "skipped_documents": len(skipped)})
        if skipped:
            self._log(
                MigrationLogLevel.WARNING,
                f"知识库「{dataset.name}」中 {len(skipped)} 个文档没有可迁移的原文件"
                "（来自 Notion、网站等），未随包导出",
                node.key,
            )
        return json.dumps(
            {
                "name": dataset.name,
                "description": dataset.description or "",
                "permission": getattr(dataset.permission, "value", dataset.permission),
                "indexing_technique": dataset.indexing_technique,
                "embedding_model_provider": dataset.embedding_model_provider,
                "embedding_model": dataset.embedding_model,
                "retrieval_model": dataset.retrieval_model,
                "summary_index_setting": dataset.summary_index_setting,
                "documents": entries,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ).encode()

    def _model_secret_variables(self, provider: str, *, model_scope: bool) -> set[str] | None:
        """The secret fields of ``provider``'s credential form, or None when the schema is unavailable."""
        try:
            configuration = (
                create_plugin_provider_manager(tenant_id=self._tenant_id)
                .get_configurations(self._tenant_id)
                .get(provider)
            )
        except Exception:
            logger.warning("resource migration: reading model provider %s failed", provider, exc_info=True)
            configuration = None
        if configuration is None:
            return None
        schema = (
            configuration.provider.model_credential_schema
            if model_scope
            else configuration.provider.provider_credential_schema
        )
        return set(configuration.extract_secret_variables(schema.credential_form_schemas if schema else []))

    def _add_agent_wiring(self, resource: PackageResource, node: SourceNode, text: str) -> None:
        """Record, per Agent package of the DSL, what the portable package dropped (``agent_wiring``)."""
        if not node.souls:
            return
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            return
        souls: dict[str, dict[str, Any]] = {}
        if node.type == ResourceType.AGENT:
            package_ref = (data.get("agent") or {}).get("package_ref")
            if package_ref:
                souls[str(package_ref)] = node.souls[0]
        else:
            for node_id, package_ref in package_refs_by_node(data).items():
                if node_id in node.node_souls:
                    souls.setdefault(package_ref, node.node_souls[node_id])
        wiring = {
            package_ref: extras
            for package_ref, soul in souls.items()
            if (extras := soul_extras(soul, include_secrets=self._include_secrets))
        }
        if wiring:
            resource.meta["agent_souls"] = wiring

    def _agent_dsl(self, session: Session, catalog: SourceCatalog, agent: Agent, app: App) -> str:
        """The backing Agent App's DSL, from the state the catalog said this export carries.

        For a draft export that is exactly ``export_dsl``. For a published one ``export_dsl`` would
        still hand back the shared draft whenever one exists -- and a roster agent nearly always
        has one -- so the document is assembled here from the active snapshot instead, in the
        same shape ``export_dsl`` writes for an Agent App.
        """
        soul, _skill_ids, source = catalog.agent_soul(agent)
        if source != "snapshot" or soul is None:
            return AppDslService.export_dsl(app, session=session, include_secret=self._include_secrets)

        dsl = AgentDslService(session)
        package = make_portable_agent_package(
            agent,
            AgentSoulConfig.model_validate(soul),
            workspace_skills=dsl._workspace_skills_for_export(
                tenant_id=self._tenant_id,
                agent_id=agent.id,
                snapshot_id=agent.active_config_snapshot_id,
                include_draft=False,
            ),
        )
        packages = {"agent_1": package}
        dependencies = DependenciesAnalysisService.generate_dependencies(
            tenant_id=self._tenant_id, dependencies=dsl.extract_package_dependencies(packages)
        )
        export_data: dict[str, Any] = {
            "version": CURRENT_APP_DSL_VERSION,
            "kind": "app",
            "app": {
                "name": app.name,
                "mode": getattr(app.mode, "value", app.mode),
                "icon": app.icon,
                "icon_type": app.icon_type.value if isinstance(app.icon_type, IconType) else app.icon_type,
                "icon_background": app.icon_background,
                "description": app.description,
                "use_icon_as_answer_icon": app.use_icon_as_answer_icon,
            },
            "agent": {"package_ref": "agent_1"},
            "agent_packages": {key: value.model_dump(mode="json") for key, value in packages.items()},
            "dependencies": [jsonable_encoder(item.model_dump()) for item in dependencies],
        }
        return yaml.dump(export_data, allow_unicode=True)

    def _export_agent_files(self, session: Session, writer: PackageWriter, node: SourceNode) -> list[dict[str, Any]]:
        """Copy the files the node's Agent Souls carry into ``files/``.

        Upstream's portable package keeps each entry's name, size and hash but blanks its file id
        and marks it missing. The hash is what the importer matches on to put the file back.
        """
        exported: list[dict[str, Any]] = []
        for soul in node.souls:
            for ref in refs_module.agent_file_refs(soul):
                file_id = ref.get("file_id")
                if not file_id:
                    continue
                loaded = self._load_file(session, str(ref.get("file_kind") or "tool_file"), str(file_id))
                if loaded is None:
                    self._log(
                        MigrationLogLevel.WARNING,
                        f"{node.name}：附件「{ref['name']}」的文件已丢失，未能打包",
                        node.key,
                    )
                    continue
                content, mime_type = loaded
                digest = writer.add_file(name=str(ref["name"]), payload=content, mime_type=mime_type)
                exported.append(
                    {
                        "section": ref["section"],
                        "name": ref["name"],
                        "hash": ref.get("hash"),
                        "file_kind": ref.get("file_kind") or "tool_file",
                        "mime_type": mime_type,
                        "sha256": digest,
                    }
                )
        return exported

    def _load_file(self, session: Session, file_kind: str, file_id: str) -> tuple[bytes, str | None] | None:
        try:
            if file_kind == "upload_file":
                upload = session.scalar(
                    select(UploadFile).where(UploadFile.id == file_id, UploadFile.tenant_id == self._tenant_id)
                )
                return (storage.load_once(upload.key), upload.mime_type) if upload else None
            tool_file = session.scalar(
                select(ToolFile).where(ToolFile.id == file_id, ToolFile.tenant_id == self._tenant_id)
            )
            return (storage.load_once(tool_file.file_key), tool_file.mimetype) if tool_file else None
        except Exception:
            logger.warning("resource migration: cannot load %s %s", file_kind, file_id, exc_info=True)
            return None

    @staticmethod
    def _collect_plugins(text: str, plugins: dict[str, dict[str, Any]]) -> None:
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError:
            return
        for dependency in data.get("dependencies") or []:
            if isinstance(dependency, dict):
                plugins.setdefault(json.dumps(dependency, sort_keys=True), dependency)

    def _require(self, session: Session, model: Any, resource_id: str) -> Any:
        row = session.scalar(select(model).where(model.id == resource_id, model.tenant_id == self._tenant_id))
        if row is None:
            raise LookupError("资源不存在")
        return row


def _json_or(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


_TYPE_LABELS = {
    ResourceType.APP: "应用",
    ResourceType.AGENT: "智能体",
    ResourceType.SKILL: "技能",
    ResourceType.WORKFLOW_TOOL: "工作流工具",
    ResourceType.API_TOOL: "自定义工具",
    ResourceType.MCP: "MCP 服务",
    ResourceType.TOOL_CREDENTIAL: "工具凭据",
    ResourceType.MODEL_CREDENTIAL: "模型凭据",
    ResourceType.DATASET: "知识库",
}


def _type_label(resource_type: ResourceType) -> str:
    return _TYPE_LABELS[resource_type]
