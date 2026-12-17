"""Declarative StaffOS Product Manifest generator and Flask endpoint.

Exposes ``GET /.well-known/staffos-manifest.yaml`` with ``X-Manifest-Sha256`` so StaffOS
``platform-iam`` (``NacosProductDiscoveryService``) automatically discovers and synchronizes
AgentStudio's routing, menus, semantic permissions, and role templates without manual DB edits.

Permissions intentionally omit ``url`` (``api_url``) so ``platform-gateway``'s coarse
``PlatformRbacAuthorizationFilter`` does not reject AgentStudio's internal ``/console/api/**``
endpoints; instead, ``platform-iam`` grants those semantic codes to roles, ``/auth/me`` returns
them in ``permissions[]``, and AgentStudio's own ``staffos.portal_access.guard`` enforces
fine-grained per-resource + function-code authorization.
"""

from __future__ import annotations

import hashlib

import yaml
from flask import Blueprint, Response

from configs import dify_config

MANIFEST_PATH = "/.well-known/staffos-manifest.yaml"

staffos_manifest_bp = Blueprint("staffos_staffos_manifest", __name__)


def resolved_backend_uri() -> str:
    """Backend upstream URI written into the manifest."""
    explicit = dify_config.STAFFOS_PLATFORM_BACKEND_URI.strip()
    if explicit:
        return explicit
    if dify_config.STAFFOS_PLATFORM_NACOS_ENABLED:
        service = dify_config.STAFFOS_PLATFORM_NACOS_SERVICE_NAME.strip() or "agentstudio-api"
        return f"lb://{service}"
    return "http://api:5001"


def build_manifest_dict() -> dict[str, object]:
    """Build the product manifest dictionary conforming to StaffOS ``product-manifest.schema.json`` v1.0."""
    key = dify_config.STAFFOS_PLATFORM_PRODUCT_KEY
    name = dify_config.STAFFOS_PLATFORM_PRODUCT_NAME.strip() or "智能体平台"
    version = dify_config.STAFFOS_PLATFORM_PRODUCT_VERSION
    frontend_uri = dify_config.STAFFOS_PLATFORM_FRONTEND_URI
    backend_uri = resolved_backend_uri()

    # Semantic codes align with ``staffos.portal_access.policy`` so role grants in StaffOS IAM
    # drive AgentStudio's workspace admin role and agent-level capabilities directly.
    agent_permissions = [
        {"code": f"{key}:agent:read", "name": "查看智能体", "type": "BUTTON", "auditEnabled": False},
        {"code": f"{key}:agent:create", "name": "新建智能体", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:edit", "name": "编辑智能体", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:debug", "name": "调试与运行智能体", "type": "BUTTON", "auditEnabled": False},
        {"code": f"{key}:agent:publish", "name": "发布智能体版本", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:api-manage", "name": "管理智能体访问凭据", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:logs", "name": "查看智能体日志", "type": "BUTTON", "auditEnabled": False},
        {"code": f"{key}:agent:monitor", "name": "查看智能体监控", "type": "BUTTON", "auditEnabled": False},
        {"code": f"{key}:agent:grant", "name": "管理智能体资源授权", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:export", "name": "导入导出智能体 DSL", "type": "BUTTON", "auditEnabled": True},
        {"code": f"{key}:agent:delete", "name": "删除智能体", "type": "BUTTON", "auditEnabled": True},
    ]

    menus = [
        {
            "code": f"{key}:overview",
            "name": "总览",
            "path": "/",
            "sort": 10,
            "openMode": "self",
        },
        {
            "code": f"{key}:apps",
            "name": "应用中心",
            "path": "/apps",
            "sort": 20,
            "openMode": "self",
        },
        {
            "code": f"{key}:agents",
            "name": "智能体",
            "path": "/agents",
            "sort": 30,
            "openMode": "self",
            "permissions": agent_permissions,
        },
        {
            "code": f"{key}:datasets",
            "name": "知识库",
            "path": "/datasets",
            "sort": 40,
            "openMode": "self",
        },
        {
            "code": f"{key}:skills",
            "name": "技能中心",
            "path": "/skills",
            "sort": 50,
            "openMode": "self",
        },
        {
            "code": f"{key}:workspace",
            "name": "工作空间管理",
            "path": "/resource-access",
            "sort": 60,
            "openMode": "self",
            "permissions": [
                {
                    "code": f"{key}:workspace:admin",
                    "name": "工作空间管理员",
                    "type": "BUTTON",
                    "auditEnabled": True,
                }
            ],
        },
    ]

    all_menu_codes = [f"{key}:overview", f"{key}:apps", f"{key}:agents", f"{key}:datasets", f"{key}:skills"]
    all_agent_codes = [perm["code"] for perm in agent_permissions]

    role_templates = [
        {
            "code": f"{key}:role:admin",
            "name": f"{name}管理员",
            "description": "具备工作空间管理、模型与插件配置、资源授权及全部智能体操作权限",
            "strategy": "additive",
            "grants": [*all_menu_codes, f"{key}:workspace", f"{key}:workspace:admin", *all_agent_codes],
        },
        {
            "code": f"{key}:role:developer",
            "name": f"{name}开发者",
            "description": "具备应用、知识库、技能及智能体的创建、编排、调试与发布权限",
            "strategy": "additive",
            "grants": [*all_menu_codes, *all_agent_codes],
        },
        {
            "code": f"{key}:role:viewer",
            "name": f"{name}使用者",
            "description": "具备已授权应用与智能体的查看、对话与运行权限",
            "strategy": "additive",
            "grants": [
                *all_menu_codes,
                f"{key}:agent:read",
                f"{key}:agent:debug",
                f"{key}:agent:monitor",
            ],
        },
    ]

    return {
        "schemaVersion": "1.0",
        "product": {
            "key": key,
            "name": name,
            "productLine": "AI_STUDIO",
            "version": version,
            "embedMode": "iframe-sdk",
            "sort": 20,
            "description": "企业级智能体与大模型应用开发平台（应用中心、智能体编排、知识库、技能与运维审计）",
        },
        "routing": {
            "frontend": {
                "mountPath": f"/apps/{key}",
                "uri": frontend_uri,
                "healthCheck": "/signin",
            },
            "backend": {
                "mountPath": f"/api/{key}",
                "stripPrefix": 2,
                "uri": backend_uri,
                "healthCheck": "/health",
                "connectTimeoutMs": 5000,
                "responseTimeoutMs": 300000,
            },
        },
        "menus": menus,
        "roleTemplates": role_templates,
    }


def render_manifest_yaml() -> str:
    """Serialize the product manifest to stable UTF-8 YAML."""
    return yaml.safe_dump(build_manifest_dict(), allow_unicode=True, sort_keys=False)


def manifest_sha256(content: str) -> str:
    """Lowercase SHA-256 hex digest matching StaffOS ``ManifestParser.sha256Hex``."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@staffos_manifest_bp.route(MANIFEST_PATH, methods=["GET"])
def serve_staffos_manifest() -> Response:
    content = render_manifest_yaml()
    response = Response(content, status=200, mimetype="application/yaml")
    response.headers["Content-Type"] = "application/yaml; charset=utf-8"
    response.headers["X-Manifest-Sha256"] = manifest_sha256(content)
    response.headers["Cache-Control"] = "no-store"
    return response
