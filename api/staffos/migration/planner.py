"""Comparing an uploaded package with this workspace, before anything is written.

The analysis is what the import tab shows after an upload: every packaged resource with what it
matched here, the strategies it allows and the one suggested, plus everything the package needs
but does not carry -- knowledge bases (matched by name), MCP servers of packages from before they
travelled, and plugins this workspace has not installed. Plugins are only reported: the
deployments this runs in reach no marketplace, so they are installed by hand before importing.

It is advisory, not binding. The workspace can change between the analysis and the confirmation,
so the importer matches again at execution time and applies the chosen strategy to what it finds
then (see ``importer``). What the analysis guarantees is that the person confirming saw an honest
picture of the moment they looked.
"""

from __future__ import annotations

import logging
from typing import Any

from packaging.version import InvalidVersion
from packaging.version import parse as parse_version
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs import dify_config
from core.plugin.entities.plugin import PluginDependency
from models.dataset import Dataset
from services.plugin.dependencies_analysis import DependenciesAnalysisService

from .matching import Matcher, allowed_strategies, suggested_strategy
from .package import Manifest, PackageResource, ResourceType

logger = logging.getLogger(__name__)


def match_datasets(session: Session, *, tenant_id: str, manifest: Manifest) -> list[dict[str, Any]]:
    """Each referenced knowledge base, and the one here it will be pointed at, if any."""
    result: list[dict[str, Any]] = []
    for ref in manifest.external_refs.datasets:
        dataset = session.scalar(select(Dataset).where(Dataset.tenant_id == tenant_id, Dataset.id == ref.id))
        by = "id"
        if dataset is None and ref.name:
            dataset = session.scalar(
                select(Dataset).where(Dataset.tenant_id == tenant_id, Dataset.name == ref.name).limit(1)
            )
            by = "name"
        result.append(
            {
                "id": ref.id,
                "name": ref.name,
                "referenced_by": ref.referenced_by,
                "target_id": dataset.id if dataset else None,
                "target_name": dataset.name if dataset else None,
                "by": by if dataset else None,
            }
        )
    return result


def missing_plugins(tenant_id: str, manifest: Manifest) -> dict[str, Any]:
    dependencies = []
    for raw in manifest.external_refs.plugins:
        try:
            dependencies.append(PluginDependency.model_validate(raw))
        except Exception:
            continue
    if not dependencies:
        return {"checked": True, "missing": []}
    try:
        leaked = DependenciesAnalysisService.get_leaked_dependencies(tenant_id=tenant_id, dependencies=dependencies)
    except Exception:
        # The plugin daemon being down must not block an import of resources that may not need
        # it; the import itself reports what fails to resolve.
        logger.warning("resource migration: cannot check plugin dependencies", exc_info=True)
        return {"checked": False, "missing": []}
    return {"checked": True, "missing": [item.model_dump(mode="json") for item in leaked]}


#: App modes upstream keeps a draft for; an import into one changes nothing live until it is published.
_DRAFTED_MODES = frozenset({"workflow", "advanced-chat"})


def _inputs(resource: PackageResource) -> dict[str, Any]:
    """What the person importing may type in for this resource, which ``confirm`` then accepts.

    MCP servers take their URL and header values: what differs between environments, and what a
    package exported without secrets does not have. ``server_url`` is ``required`` when the package
    has none, so a new server could not be created without it. Model credentials take the secret
    fields the package left behind (an API key, typically), by the names of the provider's form;
    custom (API) tools their key, by the name it has in the tool's credentials.
    """
    if resource.type in (ResourceType.MODEL_CREDENTIAL, ResourceType.API_TOOL):
        missing = list(resource.meta.get("missing_secrets") or [])
        return {"credentials": missing} if missing else {}
    if resource.type != ResourceType.MCP:
        return {}
    return {
        "server_url": "optional" if resource.meta.get("credentials_included") else "required",
        "headers": list(resource.meta.get("header_names") or []),
    }


def analyze(session: Session, *, tenant_id: str, manifest: Manifest) -> dict[str, Any]:
    matcher = Matcher(session, tenant_id=tenant_id, source_tenant_id=manifest.source.tenant_id)
    required_by: dict[str, list[str]] = {}
    for resource in manifest.resources:
        for dependency in resource.depends_on:
            required_by.setdefault(dependency, []).append(resource.key)

    packaged = {resource.key for resource in manifest.resources}
    resources: list[dict[str, Any]] = []
    for resource in manifest.resources:
        match = matcher.match(resource)
        notes: list[str] = []
        if match and match.incompatible:
            notes.append(match.incompatible)
        if (
            resource.type in (ResourceType.APP, ResourceType.AGENT)
            and manifest.options.include_secrets
            and resource.app_api_keys_file
        ):
            notes.append("包内含应用 API Key，将原值导入该资源在本环境的对应应用")
            if match is not None and match.by in ("lineage", "id"):
                notes.append("为已有的同一应用创建副本时，需为副本生成自己的 API Key")
        if resource.type == ResourceType.API_TOOL and not resource.meta.get("credentials_included"):
            if "missing_secrets" not in resource.meta:
                # A package from before the import plan could ask for the key.
                notes.append("包内不含该工具的鉴权密钥，新建后需在目标环境重新填写")
            elif resource.meta["missing_secrets"] and match is None:
                notes.append(
                    "包内不含该工具的鉴权密钥（导出时未包含密钥）：请在下方填写，"
                    "留空则新建后需在「工具 → 自定义」中重新填写，用到它的节点才能运行"
                )
        inputs = _inputs(resource)
        if resource.type == ResourceType.MCP:
            if inputs.get("server_url") == "required" and match is None:
                notes.append("包内不含服务地址（导出时未包含密钥）：新建前请在下方填写本环境的服务地址")
            elif match is None:
                notes.append("可在下方改填本环境的服务地址，留空则使用迁移包中的地址")
            if resource.meta.get("uses_oauth"):
                notes.append("该服务使用 OAuth 授权：授权不随包迁移，导入后需在「工具 → MCP」中重新授权")
        if resource.type == ResourceType.TOOL_CREDENTIAL:
            if match is None and not resource.meta.get("credentials_included"):
                notes.append(
                    "包内不含凭据的值，本环境也没有该工具的授权：导入后需在「工具」中授权，引用它的节点才能运行"
                )
            elif match is not None and match.by == "provider":
                notes.append("本环境已有该工具的其他授权，默认沿用")
        if resource.type == ResourceType.DATASET:
            count = int(resource.meta.get("document_count") or 0)
            if match is None:
                notes.append(
                    f"将在本环境新建该知识库并上传 {count} 个文档，导入后在后台重新切片、建立索引；完成前检索不到内容"
                )
                if resource.meta.get("indexing_technique") == "high_quality":
                    notes.append(
                        f"建立索引要用嵌入模型 {resource.meta.get('embedding_model') or ''}：请确认本环境已配置该模型"
                    )
            else:
                notes.append("本环境已有该知识库，默认沿用；选「创建副本」会另建一份并重新上传文档")
            if resource.meta.get("skipped_documents"):
                notes.append(f"{resource.meta['skipped_documents']} 个来自 Notion、网站等外部数据源的文档不随包迁移")
        if resource.type == ResourceType.MODEL_CREDENTIAL:
            missing_secrets = resource.meta.get("missing_secrets") or []
            if match is None:
                if missing_secrets:
                    notes.append(
                        f"包内不含 {'、'.join(missing_secrets)} 的值（导出时未包含密钥）：请在下方填写，"
                        "否则该凭据不会创建，用到它的模型在本环境无法调用"
                    )
                notes.append("创建时会调用一次模型校验凭据：请确认本环境已安装对应的模型插件，并能访问模型服务")
            elif match.by == "provider":
                notes.append("本环境已为该模型配置了凭据，默认沿用")
        outside = [key for key in resource.depends_on if key not in packaged]
        if outside:
            notes.append(f"有 {len(outside)} 个依赖不在包内，将按目标环境已有资源关联")
        if resource.type == ResourceType.APP:
            if resource.meta.get("workflow_tool_version"):
                notes.append(f"使用工作流工具实际绑定的发布版本：{resource.meta['workflow_tool_version']}")
            if resource.meta.get("source_app_id"):
                notes.append("所选应用状态与工具版本不同，本项是独立的工具版本副本，不携带原应用 API Key")
            mode = resource.meta.get("mode")
            if match is not None and mode not in _DRAFTED_MODES and not match.incompatible:
                # Upstream keeps no draft for these: the saved config is the one users talk to.
                notes.append("该类应用没有草稿，覆盖后立即对使用者生效")
            if any(
                item.type == ResourceType.WORKFLOW_TOOL and item.meta.get("app_id") == resource.id
                for item in manifest.resources
            ):
                notes.append("被工作流工具引用：新建或创建副本时会为其发布首个版本（工具只能运行已发布的应用）")
        resources.append(
            {
                "key": resource.key,
                "type": resource.type.value,
                "id": resource.id,
                "name": resource.name,
                "selected": resource.selected,
                "published": resource.published,
                "depends_on": resource.depends_on,
                "required_by": required_by.get(resource.key, []),
                "meta": {key: resource.meta.get(key) for key in ("mode", "icon", "icon_type", "icon_background")},
                "status": "new" if match is None else ("conflict" if match.by == "name" else "matched"),
                "match": match.to_dict() if match else None,
                "allowed": allowed_strategies(resource, match),
                "suggested": suggested_strategy(resource, match),
                "notes": notes,
                "inputs": inputs,
            }
        )

    warnings: list[str] = []
    try:
        source_version, local_version = (
            parse_version(manifest.source.app_version),
            parse_version(dify_config.project.version),
        )
        if source_version.release[:2] != local_version.release[:2]:
            warnings.append(
                f"迁移包来自 {manifest.source.app_version}，本环境为 {dify_config.project.version}，"
                "跨版本导入时 DSL 会按本环境版本自动升级"
            )
    except InvalidVersion:
        pass
    if manifest.source.tenant_id == tenant_id:
        warnings.append("迁移包导出自当前工作空间，导入将作用于这些资源本身")
    for provider in manifest.external_refs.mcp_providers:
        warnings.append(f"MCP 服务「{provider.name or provider.id}」需在本环境另行配置")
    plugins = missing_plugins(tenant_id, manifest)
    if plugins["missing"]:
        warnings.append(
            f"本环境缺少 {len(plugins['missing'])} 个插件（见下方列表）：内网环境无法从插件市场自动安装，"
            "请先在「插件」中上传安装，否则依赖它们的模型、工具节点和工具凭据导入后无法使用"
        )

    return {
        "package": {
            "source": manifest.source.model_dump(mode="json"),
            "options": manifest.options.model_dump(mode="json"),
            "resource_count": len(manifest.resources),
            "file_count": len(manifest.files),
        },
        "resources": resources,
        "datasets": match_datasets(session, tenant_id=tenant_id, manifest=manifest),
        "mcp_providers": [ref.model_dump() for ref in manifest.external_refs.mcp_providers],
        "plugins": plugins,
        "warnings": warnings,
    }
