"""Row builders and fakes shared by the resource migration tests."""

from __future__ import annotations

import json
from datetime import datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.account import Account, Tenant, TenantAccountJoin, TenantAccountRole
from models.agent import (
    Agent,
    AgentConfigDraft,
    AgentConfigDraftType,
    AgentConfigSnapshot,
    AgentScope,
    AgentSource,
    AgentStatus,
)
from models.agent_config_entities import AgentSoulConfig
from models.dataset import Dataset, DatasetProcessRule, Document
from models.model import App, UploadFile
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential
from models.skill import AgentSkillBinding, Skill, SkillDraftFile, SkillFileKind, SkillFileStorage
from models.tools import ApiToolProvider, BuiltinToolProvider, MCPToolProvider, WorkflowToolProvider
from models.workflow import Workflow

BASE_TIME = datetime(2026, 10, 22, 9, 0, 0)


def new_id() -> str:
    return str(uuid4())


def insert(session: Session, model: type, /, **values: object) -> None:
    session.execute(sa.insert(model.__table__).values(**values))


def make_tenant(session: Session, name: str = "workspace") -> str:
    tenant_id = new_id()
    insert(session, Tenant, id=tenant_id, name=name, created_at=BASE_TIME, updated_at=BASE_TIME)
    return tenant_id


def make_account(session: Session, tenant_id: str, *, role: TenantAccountRole = TenantAccountRole.OWNER) -> str:
    account_id = new_id()
    insert(
        session,
        Account,
        id=account_id,
        name="管理员",
        email=f"{account_id[:8]}@example.com",
        status="active",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    insert(
        session,
        TenantAccountJoin,
        id=new_id(),
        tenant_id=tenant_id,
        account_id=account_id,
        role=role,
        current=True,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return account_id


def make_app(
    session: Session,
    tenant_id: str,
    *,
    name: str = "app",
    mode: str = "workflow",
    app_id: str | None = None,
    workflow_id: str | None = None,
) -> str:
    app_id = app_id or new_id()
    insert(
        session,
        App,
        id=app_id,
        tenant_id=tenant_id,
        name=name,
        mode=mode,
        enable_site=True,
        enable_api=True,
        workflow_id=workflow_id,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return app_id


def make_workflow(
    session: Session, tenant_id: str, app_id: str, graph: dict[str, object], *, version: str = "draft"
) -> str:
    workflow_id = new_id()
    insert(
        session,
        Workflow,
        id=workflow_id,
        tenant_id=tenant_id,
        app_id=app_id,
        type="workflow",
        version=version,
        graph=json.dumps(graph),
        features="{}",
        created_by=new_id(),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
        environment_variables="{}",
        conversation_variables="{}",
        rag_pipeline_variables="{}",
    )
    return workflow_id


def make_agent(
    session: Session,
    tenant_id: str,
    *,
    name: str,
    app_id: str,
    soul: AgentSoulConfig | None = None,
    agent_id: str | None = None,
) -> str:
    agent_id = agent_id or new_id()
    snapshot_id = new_id()
    insert(
        session,
        AgentConfigSnapshot,
        id=snapshot_id,
        tenant_id=tenant_id,
        agent_id=agent_id,
        version=1,
        config_snapshot=soul or AgentSoulConfig(),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    insert(
        session,
        Agent,
        id=agent_id,
        tenant_id=tenant_id,
        name=name,
        description="",
        role="",
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        status=AgentStatus.ACTIVE,
        app_id=app_id,
        backing_app_id=app_id,
        active_config_snapshot_id=snapshot_id,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    insert(
        session,
        AgentConfigDraft,
        id=new_id(),
        tenant_id=tenant_id,
        agent_id=agent_id,
        draft_type=AgentConfigDraftType.DRAFT,
        draft_owner_key="",
        base_snapshot_id=snapshot_id,
        config_snapshot=soul or AgentSoulConfig(),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return agent_id


def bind_skill(session: Session, tenant_id: str, agent_id: str, skill_id: str, priority: int = 0) -> None:
    insert(
        session,
        AgentSkillBinding,
        id=new_id(),
        tenant_id=tenant_id,
        agent_id=agent_id,
        skill_id=skill_id,
        priority=priority,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


SKILL_MD = """---
name: {name}
description: 回答报销流程问题
metadata:
  display-name: {display}
---
# 报销助手

按公司制度回答。
"""


def make_skill(session: Session, tenant_id: str, *, name: str = "expense-helper", display: str = "报销助手") -> str:
    skill_id = new_id()
    insert(
        session,
        Skill,
        id=skill_id,
        tenant_id=tenant_id,
        name=name,
        display_name=display,
        icon="📄",
        description="回答报销流程问题",
        name_manually_edited=True,
        visibility="workspace",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    content = SKILL_MD.format(name=name, display=display)
    insert(
        session,
        SkillDraftFile,
        id=new_id(),
        skill_id=skill_id,
        path="SKILL.md",
        kind=SkillFileKind.FILE,
        storage=SkillFileStorage.TEXT,
        mime_type="text/markdown",
        content_text=content,
        size=len(content.encode()),
        hash="x",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return skill_id


def make_workflow_tool(session: Session, tenant_id: str, app_id: str, *, name: str = "lookup") -> str:
    provider_id = new_id()
    insert(
        session,
        WorkflowToolProvider,
        id=provider_id,
        name=name,
        label="查询",
        icon=json.dumps({"content": "🔧", "background": "#fff"}),
        app_id=app_id,
        version="1",
        user_id=new_id(),
        tenant_id=tenant_id,
        description="",
        parameter_configuration="[]",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return provider_id


def make_api_tool(session: Session, tenant_id: str, *, name: str = "weather") -> str:
    provider_id = new_id()
    insert(
        session,
        ApiToolProvider,
        id=provider_id,
        name=name,
        icon="{}",
        schema="{}",
        schema_type_str="openapi",
        user_id=new_id(),
        tenant_id=tenant_id,
        description="",
        tools_str="[]",
        credentials_str="{}",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return provider_id


def make_mcp_provider(
    session: Session,
    tenant_id: str,
    *,
    name: str = "知识检索",
    server_identifier: str = "kb-search",
    server_url_hash: str | None = None,
) -> str:
    provider_id = new_id()
    insert(
        session,
        MCPToolProvider,
        id=provider_id,
        name=name,
        server_identifier=server_identifier,
        server_url="encrypted-url",
        server_url_hash=server_url_hash or new_id().replace("-", ""),
        icon=json.dumps({"content": "🔎", "background": "#fff"}),
        tenant_id=tenant_id,
        user_id=new_id(),
        authed=True,
        tools="[]",
        timeout=30.0,
        sse_read_timeout=300.0,
        identity_mode="off",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return provider_id


def make_tool_credential(
    session: Session,
    tenant_id: str,
    *,
    provider: str = "langgenius/google/google",
    name: str = "API KEY 1",
    is_default: bool = False,
) -> str:
    credential_id = new_id()
    insert(
        session,
        BuiltinToolProvider,
        id=credential_id,
        name=name,
        tenant_id=tenant_id,
        user_id=new_id(),
        provider=provider,
        encrypted_credentials="{}",
        is_default=is_default,
        credential_type="api-key",
        expires_at=-1,
        visibility="all_team_members",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return credential_id


def make_dataset(session: Session, tenant_id: str, *, name: str) -> str:
    dataset_id = new_id()
    insert(
        session,
        Dataset,
        id=dataset_id,
        tenant_id=tenant_id,
        name=name,
        provider="vendor",
        permission="only_me",
        created_by=new_id(),
        built_in_field_enabled=False,
        enable_api=True,
        is_multimodal=False,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return dataset_id


class FakeStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def save(self, key: str, data: bytes) -> None:
        self.files[key] = data

    def load_once(self, key: str) -> bytes:
        return self.files[key]

    def delete(self, key: str) -> None:
        self.files.pop(key, None)


def make_provider_credential(
    session: Session,
    tenant_id: str,
    *,
    provider: str = "langgenius/openai/openai",
    name: str = "API KEY 1",
    config: dict[str, object] | None = None,
    current: bool = True,
) -> str:
    """A provider-level model credential; ``current`` makes it the one models run with."""
    credential_id = new_id()
    insert(
        session,
        ProviderCredential,
        id=credential_id,
        tenant_id=tenant_id,
        provider_name=provider,
        credential_name=name,
        encrypted_config=json.dumps(config or {"openai_api_key": "enc:sk"}),
        visibility="all_team_members",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    if current:
        insert(
            session,
            Provider,
            id=new_id(),
            tenant_id=tenant_id,
            provider_name=provider,
            provider_type="custom",
            is_valid=True,
            credential_id=credential_id,
            created_at=BASE_TIME,
            updated_at=BASE_TIME,
        )
    return credential_id


def make_custom_model_credential(
    session: Session,
    tenant_id: str,
    *,
    provider: str = "langgenius/openai_api_compatible/openai_api_compatible",
    model: str = "qwen2.5-72b",
    model_type: str = "llm",
    name: str = "内网 vLLM",
    config: dict[str, object] | None = None,
) -> str:
    """A custom model with its credential, current: what intranet models are configured as."""
    credential_id = new_id()
    insert(
        session,
        ProviderModelCredential,
        id=credential_id,
        tenant_id=tenant_id,
        provider_name=provider,
        model_name=model,
        model_type=model_type,
        credential_name=name,
        encrypted_config=json.dumps(config or {"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": "enc:k"}),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    insert(
        session,
        ProviderModel,
        id=new_id(),
        tenant_id=tenant_id,
        provider_name=provider,
        model_name=model,
        model_type=model_type,
        credential_id=credential_id,
        is_valid=True,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return credential_id


def make_document(
    session: Session,
    tenant_id: str,
    dataset_id: str,
    *,
    name: str,
    content: bytes | None = None,
    storage: FakeStorage | None = None,
    rules: dict[str, object] | None = None,
) -> str:
    """A knowledge base document: from an uploaded file when ``content`` is given, else from Notion."""
    document_id, rule_id = new_id(), new_id()
    insert(
        session,
        DatasetProcessRule,
        id=rule_id,
        dataset_id=dataset_id,
        mode="custom",
        rules=json.dumps(
            rules or {"pre_processing_rules": [], "segmentation": {"separator": "###", "max_tokens": 500}}
        ),
        created_by=new_id(),
        created_at=BASE_TIME,
    )
    if content is not None:
        upload_id = new_id()
        key = f"upload_files/{tenant_id}/{upload_id}.md"
        if storage is not None:
            storage.save(key, content)
        insert(
            session,
            UploadFile,
            id=upload_id,
            tenant_id=tenant_id,
            storage_type="opendal",
            key=key,
            name=f"{name}.md",
            size=len(content),
            extension="md",
            mime_type="text/markdown",
            created_by_role="account",
            created_by=new_id(),
            created_at=BASE_TIME,
            used=True,
        )
        source_type, source_info = "upload_file", {"upload_file_id": upload_id}
    else:
        source_type, source_info = "notion_import", {"notion_page_id": "p"}
    insert(
        session,
        Document,
        id=document_id,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        position=1,
        data_source_type=source_type,
        data_source_info=json.dumps(source_info),
        dataset_process_rule_id=rule_id,
        batch="b",
        name=name,
        created_from="web",
        created_by=new_id(),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
        indexing_status="completed",
        enabled=True,
        archived=False,
        doc_form="text_model",
        doc_language="Chinese Simplified",
    )
    return document_id
