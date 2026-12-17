"""A workflow app and an agent, exported from one workspace and imported into a brand-new one.

Unlike the other import tests this runs upstream's own DSL export and import (``AppDslService``)
and upstream's knowledge base creation on a real database, so what is checked is what a fresh
environment ends up with: an app whose draft workflow searches the knowledge base and calls the
MCP server, the tool credential and the model credential the import created there. Faked are only
the calls that leave the process -- the plugin daemon (dependency analysis, credential
validation), the MCP server, file storage -- and document indexing, which takes a Redis lock and
queues work for a Celery worker.
"""

from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
import sqlalchemy as sa
from flask import Flask
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from controllers.service_api.wraps import validate_and_get_api_token
from models.agent import Agent, AgentConfigDraft, AgentConfigDraftType
from models.agent_config_entities import AgentSoulConfig
from models.dataset import Dataset
from models.engine import db
from models.enums import ApiTokenType
from models.model import ApiToken, App
from models.provider import ProviderModelCredential
from models.tools import BuiltinToolProvider, MCPToolProvider
from models.workflow import Workflow
from staffos.migration import exporter as exporter_module
from staffos.migration import importer as importer_module
from staffos.migration.exporter import Exporter
from staffos.migration.importer import CREATED, Importer, ImportOptions
from staffos.migration.models import MigrationLogLevel
from staffos.migration.package import ExportVersion, PackageReader, ResourceType, resource_key
from tests.unit_tests.staffos.migration.support import (
    FakeStorage,
    insert,
    make_account,
    make_agent,
    make_app,
    make_custom_model_credential,
    make_dataset,
    make_document,
    make_mcp_provider,
    make_tenant,
    make_tool_credential,
    make_workflow,
    new_id,
)

GOOGLE = "langgenius/google/google"
COMPATIBLE = "langgenius/openai_api_compatible/openai_api_compatible"
APP_KEYS = ("app-current-key-fixture", "app-legacy-key-fixture")


def _graph(tool_credential_id: str, dataset_id: str) -> dict[str, object]:
    def node(node_id: str, data: dict[str, object], x: int) -> dict[str, object]:
        return {
            "id": node_id,
            "type": "custom",
            "data": {"title": node_id, "desc": "", "selected": False, **data},
            "position": {"x": x, "y": 200},
            "width": 240,
            "height": 90,
        }

    nodes = [
        node("start", {"type": "start", "variables": [{"variable": "q", "label": "问题", "type": "text-input"}]}, 0),
        node(
            "kr",
            {
                "type": "knowledge-retrieval",
                "query_variable_selector": ["start", "q"],
                "dataset_ids": [dataset_id],
                "retrieval_mode": "multiple",
                "multiple_retrieval_config": {"top_k": 4, "reranking_enable": False},
            },
            150,
        ),
        node(
            "llm",
            {
                "type": "llm",
                "model": {"provider": COMPATIBLE, "name": "qwen2.5-72b", "mode": "chat", "completion_params": {}},
                "prompt_template": [{"role": "system", "text": "你是助手"}, {"role": "user", "text": "{{#start.q#}}"}],
                "context": {"enabled": False, "variable_selector": []},
                "vision": {"enabled": False},
            },
            300,
        ),
        node(
            "search",
            {
                "type": "tool",
                "provider_type": "builtin",
                "provider_id": GOOGLE,
                "provider_name": GOOGLE,
                "tool_name": "google_search",
                "tool_label": "谷歌搜索",
                "credential_id": tool_credential_id,
                "tool_parameters": {"query": {"type": "mixed", "value": "{{#start.q#}}"}},
                "tool_configurations": {},
            },
            600,
        ),
        node(
            "kb",
            {
                "type": "tool",
                "provider_type": "mcp",
                "provider_id": "kb-search",
                "provider_name": "知识检索",
                "tool_name": "search",
                "tool_label": "search",
                "tool_parameters": {"query": {"type": "mixed", "value": "{{#start.q#}}"}},
                "tool_configurations": {},
            },
            900,
        ),
        node("end", {"type": "end", "outputs": [{"variable": "a", "value_selector": ["llm", "text"]}]}, 1200),
    ]
    order = ["start", "kr", "llm", "search", "kb", "end"]
    edges = [
        {
            "id": f"{a}-{b}",
            "source": a,
            "target": b,
            "sourceHandle": "source",
            "targetHandle": "target",
            "type": "custom",
            "data": {"sourceType": "x", "targetType": "y", "isInIteration": False},
        }
        for a, b in zip(order, order[1:], strict=False)
    ]
    return {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}}


class FakeMcpService:
    """The MCP server is not here: rows in, as upstream writes them, and a connection that works."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_provider(self, *, tenant_id, name, server_url, user_id, server_identifier, configuration, **_rest):
        insert(
            self._session,
            MCPToolProvider,
            id=new_id(),
            name=name,
            server_identifier=server_identifier,
            server_url=f"enc:{server_url}",
            server_url_hash=new_id(),
            icon="",
            tenant_id=tenant_id,
            user_id=user_id,
            authed=False,
            tools="[]",
            timeout=configuration.timeout,
            sse_read_timeout=configuration.sse_read_timeout,
            identity_mode="off",
            created_at=datetime(2026, 11, 8),
            updated_at=datetime(2026, 11, 8),
        )

    @staticmethod
    def reconnect_with_url(**_connection):
        return SimpleNamespace(authed=True, tools=json.dumps([{"name": "search", "description": ""}]))


@pytest.fixture
def offline(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, sqlite_engine: Engine
) -> dict[str, list[dict[str, object]]]:
    """Everything that would leave the process, answered locally."""
    calls: dict[str, list[dict[str, object]]] = {"tool": [], "model": [], "document": []}
    # Upstream's DSL import also reaches the database through Flask-SQLAlchemy (``db.engine``,
    # ``db.session``): the same database.
    monkeypatch.setattr(type(db), "engines", property(lambda _self: {None: sqlite_engine}))
    analysis = importer_module.AppDslService.__module__
    dsl_module = __import__(analysis, fromlist=["DependenciesAnalysisService"])
    for target in (dsl_module, exporter_module):
        monkeypatch.setattr(
            target.DependenciesAnalysisService, "generate_dependencies", staticmethod(lambda **_kwargs: [])
        )
        monkeypatch.setattr(
            target.DependenciesAnalysisService, "get_leaked_dependencies", staticmethod(lambda **_kwargs: [])
        )
    monkeypatch.setattr(importer_module, "MCPToolManageService", FakeMcpService)

    def add_tool_credential(*, tenant_id, provider, credentials, name, api_type, **_rest):
        credential_id = new_id()
        calls["tool"].append({"provider": provider, "credentials": credentials})
        insert(
            sqlite_session,
            BuiltinToolProvider,
            id=credential_id,
            name=name or "API KEY 1",
            tenant_id=tenant_id,
            user_id=new_id(),
            provider=provider,
            encrypted_credentials="{}",
            is_default=False,
            credential_type=str(api_type),
            expires_at=-1,
            visibility="all_team_members",
            created_at=datetime(2026, 11, 8),
            updated_at=datetime(2026, 11, 8),
        )
        sqlite_session.commit()
        return {"result": "success", "id": credential_id}

    def set_default(*, id, **_scope):
        sqlite_session.execute(
            sa.update(BuiltinToolProvider).where(BuiltinToolProvider.id == id).values(is_default=True)
        )
        sqlite_session.commit()

    monkeypatch.setattr(
        importer_module.BuiltinToolManageService, "add_builtin_tool_provider", staticmethod(add_tool_credential)
    )
    monkeypatch.setattr(importer_module.BuiltinToolManageService, "set_default_provider", staticmethod(set_default))

    class OfflineModelProviderService:
        def create_model_credential(self, *, tenant_id, provider, model_type, model, credentials, credential_name):
            calls["model"].append({"provider": provider, "model": model, "credentials": credentials})
            credential_id = make_custom_model_credential(
                sqlite_session, tenant_id, provider=provider, model=model, model_type=model_type, name=credential_name
            )
            sqlite_session.commit()
            return credential_id

    monkeypatch.setattr(importer_module, "ModelProviderService", OfflineModelProviderService)

    class OfflineFiles:
        def __init__(self, *_args: object) -> None:
            pass

        def upload_file(self, *, filename, content, **_rest):
            return SimpleNamespace(id=f"upload:{filename}:{content.decode()}")

    def create_dataset(context, *, values):
        dataset_id = make_dataset(sqlite_session, context.active_workspace_id, name=values["name"])
        dataset = sqlite_session.get(Dataset, dataset_id)
        assert dataset is not None
        dataset.indexing_technique = values["indexing_technique"]
        sqlite_session.commit()
        return {"id": dataset_id}

    def create_documents(_context, *, dataset_id, settings):
        config = importer_module.KnowledgeConfig.model_validate(settings)
        calls["document"].append({"dataset_id": dataset_id, "file_ids": config.data_source.info_list.file_info_list.file_ids})

    monkeypatch.setattr(importer_module, "FileService", OfflineFiles)
    knowledge = SimpleNamespace(
        datasets=SimpleNamespace(create_dataset_with_requested_permission=create_dataset),
        documents=SimpleNamespace(create_documents=create_documents),
    )
    monkeypatch.setattr(importer_module, "application_services", lambda: SimpleNamespace(knowledge=knowledge))
    # The source's plugin daemon would say which model credential fields are secret.
    monkeypatch.setattr(Exporter, "_model_secret_variables", lambda *_args, **_kwargs: {"api_key"})
    return calls


def _decrypt_as_upstream_would(monkeypatch: pytest.MonkeyPatch) -> None:
    """What upstream's decryption would hand back for each secret, without tenant keys or plugins."""
    monkeypatch.setattr(exporter_module, "encrypter", SimpleNamespace(decrypt_token=lambda **_kw: "sk-model"))
    monkeypatch.setattr(exporter_module.ToolManager, "get_builtin_provider", staticmethod(lambda *_args, **_kw: None))
    monkeypatch.setattr(
        exporter_module.BuiltinToolManageService,
        "create_tool_encrypter",
        staticmethod(lambda *_args, **_kw: (SimpleNamespace(decrypt=lambda _raw: {"api_key": "sk-tool"}), None)),
    )
    monkeypatch.setattr(
        exporter_module.MCPToolProvider,
        "to_entity",
        lambda _self: SimpleNamespace(
            credentials={},
            headers={},
            decrypt_server_url=lambda: "https://mcp.internal/mcp",
            decrypt_headers=lambda: {},
        ),
    )


@pytest.mark.parametrize("include_secrets", [False, True])
def test_a_workflow_app_works_in_a_brand_new_workspace(
    sqlite_session: Session,
    offline: dict[str, list[dict[str, object]]],
    monkeypatch: pytest.MonkeyPatch,
    include_secrets: bool,
):
    source = make_tenant(sqlite_session, "源环境")
    make_account(sqlite_session, source)
    server = make_mcp_provider(sqlite_session, source, server_identifier="kb-search")
    tool_credential = make_tool_credential(sqlite_session, source, provider=GOOGLE, name="生产 Key", is_default=True)
    model_credential = make_custom_model_credential(sqlite_session, source)
    files = FakeStorage()
    monkeypatch.setattr(exporter_module, "storage", files)
    dataset = make_dataset(sqlite_session, source, name="员工制度")
    sqlite_session.execute(sa.update(Dataset).where(Dataset.id == dataset).values(indexing_technique="economy"))
    make_document(sqlite_session, source, dataset, name="考勤制度", content="九点上班".encode(), storage=files)
    app_id = make_app(sqlite_session, source, name="问答流程")
    make_workflow(sqlite_session, source, app_id, _graph(tool_credential, dataset))
    sqlite_session.add_all(
        [
            ApiToken(app_id=app_id, tenant_id=source, type=ApiTokenType.APP, token=APP_KEYS[0]),
            ApiToken(app_id=app_id, tenant_id=None, type=ApiTokenType.APP, token=APP_KEYS[1]),
        ]
    )
    target = make_tenant(sqlite_session, "全新环境")
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    if include_secrets:
        _decrypt_as_upstream_would(monkeypatch)

    export_log: list[str] = []
    result = Exporter(
        tenant_id=source,
        version=ExportVersion.DRAFT,
        include_secrets=include_secrets,
        include_datasets=True,
        log=lambda level, message, _key: export_log.append(f"{level.value}: {message}"),
    ).export([resource_key(ResourceType.APP, app_id)])
    reader = PackageReader.open(result.payload)
    assert {resource.key for resource in reader.manifest.resources} == {
        f"app:{app_id}",
        f"dataset:{dataset}",
        f"mcp:{server}",
        f"tool_credential:{tool_credential}",
        f"model_credential:{model_credential}",
    }, export_log
    with ZipFile(BytesIO(result.payload)) as zip_file:
        for key in APP_KEYS:
            files_with_key = [name for name in zip_file.namelist() if key.encode() in zip_file.read(name)]
            if include_secrets:
                app_resource = reader.manifest.resource(f"app:{app_id}")
                assert app_resource is not None
                assert files_with_key == [f"files/{app_resource.app_api_keys_file}"]
            else:
                assert files_with_key == []
    # 两套部署各有自己的 Key 表。夹具共用 SQLite，导出后移除仅属于源库的 Key。
    sqlite_session.execute(sa.delete(ApiToken).where(ApiToken.app_id == app_id))
    sqlite_session.commit()

    # Without secrets, what the person importing types into the plan.
    settings = (
        {}
        if include_secrets
        else {
            f"mcp:{server}": {"server_url": "https://mcp.prod.internal/mcp"},
            f"model_credential:{model_credential}": {"credentials": {"api_key": "sk-typed"}},
        }
    )
    import_log: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(settings=settings),
        log=lambda level, message, _key: import_log.append(f"{level.value}: {message}"),
    ).run()

    actions = {item.type: item.action for item in outcome.results}
    expected_tool = CREATED if include_secrets else "skipped"
    assert actions == {
        "mcp": CREATED,
        "tool_credential": expected_tool,
        "model_credential": CREATED,
        "dataset": CREATED,
        "app": CREATED,
    }, import_log
    assert not [line for line in import_log if line.startswith(MigrationLogLevel.ERROR.value)], import_log

    sqlite_session.expire_all()
    app = sqlite_session.scalar(select(App).where(App.tenant_id == target))
    assert app is not None
    assert set(sqlite_session.scalars(select(ApiToken.token).where(ApiToken.app_id == app.id))) == (
        set(APP_KEYS) if include_secrets else set()
    )
    if include_secrets:
        for key in APP_KEYS:
            with Flask(__name__).test_request_context(headers={"Authorization": f"Bearer {key}"}):
                token = validate_and_get_api_token(ApiTokenType.APP)
                assert (token.app_id, token.tenant_id) == (app.id, target)
    assert all(key not in log for key in APP_KEYS for log in export_log + import_log)
    assert app.name == "问答流程"
    workflow = sqlite_session.scalar(select(Workflow).where(Workflow.app_id == app.id, Workflow.version == "draft"))
    assert workflow is not None
    nodes = {node["id"]: node["data"] for node in json.loads(workflow.graph)["nodes"]}
    assert set(nodes) == {"start", "kr", "llm", "search", "kb", "end"}

    # The knowledge base exists here now, with its document queued for indexing, and the
    # retrieval node searches it -- not the source's, which this workspace has never seen.
    knowledge = sqlite_session.scalar(select(Dataset).where(Dataset.tenant_id == target))
    assert knowledge is not None
    assert (knowledge.name, knowledge.indexing_technique) == ("员工制度", "economy")
    assert offline["document"] == [{"dataset_id": knowledge.id, "file_ids": ["upload:考勤制度.md:九点上班"]}]
    assert nodes["kr"]["dataset_ids"] == [knowledge.id], import_log

    mcp = sqlite_session.scalar(select(MCPToolProvider).where(MCPToolProvider.tenant_id == target))
    assert mcp is not None
    assert (mcp.server_identifier, mcp.authed) == ("kb-search", True)
    assert nodes["kb"]["provider_id"] == "kb-search"

    tool_credentials = list(
        sqlite_session.scalars(select(BuiltinToolProvider).where(BuiltinToolProvider.tenant_id == target))
    )
    if include_secrets:
        assert offline["tool"] == [{"provider": GOOGLE, "credentials": {"api_key": "sk-tool"}}]
        assert nodes["search"]["credential_id"] == tool_credentials[0].id
    else:
        # Nothing to create it from: the node runs with whatever this workspace authorises later,
        # rather than pinning a credential that only exists in the source.
        assert tool_credentials == []
        assert not nodes["search"].get("credential_id")

    model = sqlite_session.scalar(select(ProviderModelCredential).where(ProviderModelCredential.tenant_id == target))
    assert model is not None
    assert (model.provider_name, model.model_name) == (COMPATIBLE, "qwen2.5-72b")
    assert offline["model"][0]["credentials"] == {
        "endpoint_url": "http://10.0.0.8:8000/v1",
        "api_key": "sk-model" if include_secrets else "sk-typed",
    }
    assert nodes["llm"]["model"]["provider"] == COMPATIBLE


def _agent_soul(tool_credential_id: str) -> AgentSoulConfig:
    return AgentSoulConfig.model_validate(
        {
            "prompt": {"system_prompt": "你是报销助手"},
            "model": {
                "plugin_id": "langgenius/openai_api_compatible",
                "model_provider": COMPATIBLE,
                "model": "qwen2.5-72b",
            },
            "tools": {
                "dify_tools": [
                    {
                        "provider_type": "plugin",
                        "plugin_id": "langgenius/google",
                        "provider": "google",
                        "tool_name": "google_search",
                        "credential_type": "api-key",
                        "credential_ref": {"type": "provider", "id": tool_credential_id, "provider": GOOGLE},
                    },
                    {
                        "provider_type": "mcp",
                        "provider_id": "kb-search",
                        "tool_name": "search",
                        "credential_type": "unauthorized",
                    },
                ]
            },
        }
    )


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("include_secrets", [False, True])
def test_an_agent_works_in_a_brand_new_workspace(
    sqlite_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    include_secrets: bool,
):
    source = make_tenant(sqlite_session, "源环境")
    make_account(sqlite_session, source)
    server = make_mcp_provider(sqlite_session, source, server_identifier="kb-search")
    tool_credential = make_tool_credential(sqlite_session, source, provider=GOOGLE, name="生产 Key", is_default=True)
    model_credential = make_custom_model_credential(sqlite_session, source)
    agent_app = make_app(sqlite_session, source, name="报销助手", mode="agent")
    agent_id = make_agent(sqlite_session, source, name="报销助手", app_id=agent_app, soul=_agent_soul(tool_credential))
    sqlite_session.add(ApiToken(app_id=agent_app, tenant_id=source, type=ApiTokenType.APP, token=APP_KEYS[0]))
    target = make_tenant(sqlite_session, "全新环境")
    admin = make_account(sqlite_session, target)
    # Without secrets the tool cannot be authorised from the package; this workspace has its own.
    authorised_here = (
        None
        if include_secrets
        else make_tool_credential(sqlite_session, target, provider=GOOGLE, name="本环境的", is_default=True)
    )
    sqlite_session.commit()
    if include_secrets:
        _decrypt_as_upstream_would(monkeypatch)

    export_log: list[str] = []
    result = Exporter(
        tenant_id=source,
        version=ExportVersion.DRAFT,
        include_secrets=include_secrets,
        log=lambda level, message, _key: export_log.append(f"{level.value}: {message}"),
    ).export([resource_key(ResourceType.AGENT, agent_id)])
    reader = PackageReader.open(result.payload)
    assert {resource.key for resource in reader.manifest.resources} == {
        f"agent:{agent_id}",
        f"mcp:{server}",
        f"tool_credential:{tool_credential}",
        f"model_credential:{model_credential}",
    }, export_log
    sqlite_session.execute(sa.delete(ApiToken).where(ApiToken.app_id == agent_app))
    sqlite_session.commit()

    settings = (
        {}
        if include_secrets
        else {
            f"mcp:{server}": {"server_url": "https://mcp.prod.internal/mcp"},
            f"model_credential:{model_credential}": {"credentials": {"api_key": "sk-typed"}},
        }
    )
    import_log: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(settings=settings),
        log=lambda level, message, _key: import_log.append(f"{level.value}: {message}"),
    ).run()

    actions = {item.type: item.action for item in outcome.results}
    assert actions == {
        "mcp": CREATED,
        "tool_credential": CREATED if include_secrets else "skipped",
        "model_credential": CREATED,
        "agent": CREATED,
    }, import_log
    assert not [line for line in import_log if line.startswith(MigrationLogLevel.ERROR.value)], import_log
    # Upstream warns that every tool of an imported Agent needs authorising. The plugin tool was
    # wired to a credential here and the MCP server is authorised by its own headers, so neither
    # warning would be true.
    assert not [line for line in import_log if "requires authorization" in line], import_log

    sqlite_session.expire_all()
    agent = sqlite_session.scalar(select(Agent).where(Agent.tenant_id == target))
    assert agent is not None
    assert agent.name == "报销助手"
    assert sqlite_session.scalar(select(ApiToken.token).where(ApiToken.app_id == agent.app_id)) == (
        APP_KEYS[0] if include_secrets else None
    )
    draft = sqlite_session.scalar(
        select(AgentConfigDraft).where(
            AgentConfigDraft.agent_id == agent.id, AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT
        )
    )
    assert draft is not None
    soul = draft.config_snapshot
    assert soul.model is not None
    assert (soul.model.model_provider, soul.model.model) == (COMPATIBLE, "qwen2.5-72b")
    google, kb = soul.tools.dify_tools
    created_here = sqlite_session.scalar(
        select(BuiltinToolProvider.id).where(
            BuiltinToolProvider.tenant_id == target, BuiltinToolProvider.name == "生产 Key"
        )
    )
    expected = created_here if include_secrets else authorised_here
    # Wired to a credential this workspace has, so the composer shows it authorised and it runs.
    assert google.credential_ref is not None
    assert google.credential_ref.id == expected, import_log
    assert google.credential_type == "api-key"
    assert kb.provider_id == "kb-search"
    model = sqlite_session.scalar(select(ProviderModelCredential).where(ProviderModelCredential.tenant_id == target))
    assert model is not None
    assert model.model_name == "qwen2.5-72b"
