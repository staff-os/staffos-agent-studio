"""What a resource needs from its environment: MCP servers, tool credentials, Agent secrets.

A fresh environment has none of it, so these travel with the resources that use them: the closure
pulls them in, the import creates them before anything that calls them, and every reference --
in tool nodes, in an Agent (strategy) node's tool list, in an Agent Soul -- is pointed at what was
created. MCP and credential writes go through fakes of upstream's services here: the real ones
encrypt with tenant keys and call the MCP server and the plugin daemon.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.tools import BuiltinToolProvider, MCPToolProvider
from services.entities.dsl_entities import ImportStatus
from staffos.migration import importer as importer_module
from staffos.migration import service as service_module
from staffos.migration.agent_wiring import bind_tool_credentials, provider_authorised, restore_secrets, soul_extras
from staffos.migration.catalog import SourceCatalog
from staffos.migration.importer import CREATED, Importer, ImportOptions, ImportOutcome
from staffos.migration.matching import COPY, CREATE, SKIP, Matcher, allowed_strategies, suggested_strategy
from staffos.migration.models import MigrationResourceMap
from staffos.migration.package import (
    ExportVersion,
    Manifest,
    PackageOptions,
    PackageReader,
    PackageResource,
    PackageSource,
    PackageWriter,
    ResourceType,
    resource_key,
)
from staffos.migration.planner import analyze
from staffos.migration.refs import Remap, collect, rewrite
from staffos.migration.service import MigrationError, _open_settings, _seal_settings
from tests.unit_tests.staffos.migration.support import (
    insert,
    make_account,
    make_app,
    make_mcp_provider,
    make_tenant,
    make_tool_credential,
    make_workflow,
    new_id,
)

GOOGLE = "langgenius/google/google"
SOURCE_TENANT = "source-tenant"


# -- references ------------------------------------------------------------------------------------


class TestReferences:
    def test_an_agent_strategy_nodes_tools_are_found_and_pointed_at_the_target(self):
        tools = [
            {"type": "workflow", "provider_name": "wf-source", "tool_name": "lookup", "tool_label": "查询"},
            {"type": "mcp", "provider_name": "kb-search", "tool_name": "search", "provider_show_name": "知识检索"},
            {"type": "builtin", "provider_name": GOOGLE, "tool_name": "search", "credential_id": "cred-source"},
        ]
        document = {"nodes": [{"data": {"type": "agent", "agent_parameters": {"tools": {"value": tools}}}}]}

        refs = collect(document)
        assert refs.workflow_tools == {"wf-source"}
        assert refs.mcp_providers == {"kb-search": "知识检索"}
        assert refs.builtin_tools == {GOOGLE: {"cred-source"}}

        rewrite(
            document,
            Remap(
                tool_ids={"wf-source": "wf-here"},
                tool_names={"wf-source": "lookup_2"},
                mcp_ids={"kb-search": "kb-search-2"},
                credential_ids={"cred-source": "cred-here"},
            ),
        )
        # ``provider_name`` *is* the id in this shape, so it takes the new id, not the new name.
        assert [tool["provider_name"] for tool in tools] == ["wf-here", "kb-search-2", GOOGLE]
        assert tools[2]["credential_id"] == "cred-here"

    def test_a_credential_only_the_source_has_is_dropped_so_the_default_is_used(self):
        node = {"type": "tool", "provider_type": "builtin", "provider_id": GOOGLE, "credential_id": "gone"}
        soul_tool = {
            "provider_type": "plugin",
            "plugin_id": "langgenius/google",
            "provider": "google",
            "tool_name": "search",
            "credential_type": "api-key",
            "credential_ref": {"type": "provider", "id": "gone"},
        }
        kept = {"type": "tool", "provider_type": "builtin", "provider_id": GOOGLE, "credential_id": "here"}
        document = {
            "graph": {"nodes": [{"data": node}, {"data": kept}]},
            "soul": {"tools": {"dify_tools": [soul_tool]}},
        }

        assert collect(document).builtin_tools == {GOOGLE: {"gone", "here"}}
        rewrite(document, Remap(), credential_exists=lambda credential_id: credential_id == "here")

        assert "credential_id" not in node
        assert kept["credential_id"] == "here"
        # A Soul tool claiming a credential type must name one, so it is marked unauthorised.
        assert (soul_tool["credential_ref"], soul_tool["credential_type"]) == (None, "unauthorized")

    def test_an_mcp_reference_by_row_id_is_normalised_to_the_identifier_here(self):
        node = {"type": "tool", "provider_type": "mcp", "provider_id": "row-id", "tool_name": "search"}
        rewrite({"nodes": [node]}, Remap(mcp_ids={"row-id": "kb-search"}))
        assert node["provider_id"] == "kb-search"


# -- the closure -----------------------------------------------------------------------------------


def test_the_closure_carries_mcp_servers_and_the_credentials_tools_run_with(sqlite_session: Session):
    tenant = make_tenant(sqlite_session)
    server = make_mcp_provider(sqlite_session, tenant, server_identifier="kb-search")
    default = make_tool_credential(sqlite_session, tenant, name="默认", is_default=True)
    pinned = make_tool_credential(sqlite_session, tenant, name="备用")
    make_tool_credential(sqlite_session, tenant, name="没人用")
    app_id = make_app(sqlite_session, tenant, name="检索流程")
    graph = {
        "nodes": [
            {"id": "a", "data": {"type": "tool", "provider_type": "mcp", "provider_id": "kb-search"}},
            {"id": "b", "data": {"type": "tool", "provider_type": "builtin", "provider_id": GOOGLE}},
            {
                "id": "c",
                "data": {"type": "tool", "provider_type": "builtin", "provider_id": GOOGLE, "credential_id": pinned},
            },
            {"id": "d", "data": {"type": "tool", "provider_type": "mcp", "provider_id": "removed-server"}},
        ]
    }
    make_workflow(sqlite_session, tenant, app_id, graph)
    sqlite_session.commit()

    resolution = SourceCatalog(sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT).resolve(
        [resource_key(ResourceType.APP, app_id)]
    )

    assert set(resolution.nodes) == {
        f"app:{app_id}",
        f"mcp:{server}",
        f"tool_credential:{default}",
        f"tool_credential:{pinned}",
    }
    assert resolution.nodes[f"mcp:{server}"].meta["server_identifier"] == "kb-search"
    assert resolution.nodes[f"tool_credential:{pinned}"].meta["credential_name"] == "备用"
    assert resolution.missing == {"mcp:removed-server": [f"app:{app_id}"]}
    assert resolution.mcp_providers == {}


# -- agent wiring ----------------------------------------------------------------------------------


def test_agent_tool_credentials_and_secrets_are_carried_and_put_back():
    soul: dict[str, object] = {
        "env": {"secret_refs": [{"name": "API_TOKEN", "value": "s3cr3t"}]},
        "tools": {
            "dify_tools": [
                {
                    "provider_type": "plugin",
                    "plugin_id": "langgenius/google",
                    "provider": "google",
                    "tool_name": "search",
                    "credential_type": "api-key",
                    "credential_ref": {"type": "provider", "id": "src-cred", "provider": GOOGLE},
                },
                {"provider_type": "builtin", "provider_id": "langgenius/time/time", "tool_name": "now"},
            ],
            "cli_tools": [
                {"id": "cli-1", "name": "gh", "env": {"secret_refs": [{"name": "GH_TOKEN", "value": "ghp"}]}}
            ],
        },
    }
    extras = soul_extras(soul, include_secrets=True)
    assert extras == {
        "tool_credentials": [{"provider": GOOGLE, "tool_name": "search", "credential_id": "src-cred"}],
        "env_secrets": {"API_TOKEN": "s3cr3t"},
        "cli_secrets": {"cli-1": {"GH_TOKEN": "ghp"}},
    }
    # Which credential a tool used is an id, not a secret; the values only travel with secrets.
    assert set(soul_extras(soul, include_secrets=False)) == {"tool_credentials"}

    # What upstream's portable package makes of it.
    portable = copy.deepcopy(soul)
    portable["env"]["secret_refs"][0].pop("value")
    portable["tools"]["cli_tools"][0]["env"]["secret_refs"][0].pop("value")
    for tool in portable["tools"]["dify_tools"]:
        tool["credential_type"], tool["credential_ref"] = "unauthorized", None

    assert restore_secrets(portable, extras) == {"API_TOKEN", "GH_TOKEN"}
    assert portable["env"]["secret_refs"][0]["value"] == "s3cr3t"

    here = {(GOOGLE, "src-cred"): ("cred-here", "api-key"), ("langgenius/time/time", None): ("time-here", "oauth2")}

    def lookup(provider: str, source_id: str | None) -> tuple[str, str] | None:
        return here.get((provider, source_id))

    assert bind_tool_credentials(portable, extras, lookup, pinned_only=True) == {GOOGLE, "google"}
    google, clock = portable["tools"]["dify_tools"]
    assert google["credential_ref"] == {"type": "provider", "id": "cred-here", "provider": GOOGLE}
    assert clock["credential_type"] == "unauthorized"
    # The default comes second, so an overwrite's own wiring can take precedence over it.
    assert bind_tool_credentials(portable, extras, lookup, pinned_only=False) == {"langgenius/time/time"}
    assert (clock["credential_ref"]["id"], clock["credential_type"]) == ("time-here", "oauth2")


def test_tools_authorised_by_their_provider_need_nothing_more_after_a_migration():
    """An API tool's key, an MCP server's headers: migrated with the provider, not per tool."""
    soul: dict[str, object] = {
        "tools": {
            "dify_tools": [
                {"provider_type": "api", "provider_id": "api-here", "provider": "天气服务", "tool_name": "get_weather"},
                {
                    "provider_type": "mcp",
                    "provider_id": "orders",
                    "tool_name": "lookup_order",
                    "credential_type": "unauthorized",
                },
                {"provider_type": "workflow", "provider_id": "wf-here", "tool_name": "report"},
                # A plugin tool has a credential of its own; only binding one says it is authorised.
                {"provider_type": "plugin", "plugin_id": "langgenius/google", "provider": "google", "tool_name": "s"},
            ]
        }
    }
    assert provider_authorised(soul) == {"api-here", "天气服务", "orders", "wf-here"}


# -- import ----------------------------------------------------------------------------------------


def _mcp_resource(*, with_secrets: bool, server_id: str) -> tuple[PackageResource, bytes]:
    document: dict[str, object] = {
        "name": "知识检索",
        "server_identifier": "kb-search",
        "icon": json.dumps({"content": "🔎", "background": "#fff"}),
        "timeout": 30,
        "sse_read_timeout": 300,
        "identity_mode": "off",
        "tools": [],
        "header_names": ["Authorization"],
    }
    if with_secrets:
        document |= {"server_url": "https://mcp.example.internal/mcp", "headers": {"Authorization": "Bearer t"}}
    resource = PackageResource(
        key=f"mcp:{server_id}",
        type=ResourceType.MCP,
        id=server_id,
        name="知识检索",
        published=True,
        meta={
            "name": "知识检索",
            "server_identifier": "kb-search",
            "server_url_hash": "f" * 64,
            "credentials_included": with_secrets,
            "header_names": ["Authorization"],
            "uses_oauth": False,
        },
    )
    return resource, json.dumps(document).encode()


def _credential_resource(credential_id: str, *, with_values: bool) -> tuple[PackageResource, bytes | None]:
    resource = PackageResource(
        key=f"tool_credential:{credential_id}",
        type=ResourceType.TOOL_CREDENTIAL,
        id=credential_id,
        name="google · API KEY 1",
        published=True,
        meta={
            "provider": GOOGLE,
            "credential_name": "API KEY 1",
            "credential_type": "api-key",
            "is_default": True,
            "visibility": "all_team_members",
            "expires_at": -1,
            "credentials_included": with_values,
        },
    )
    payload = json.dumps({"credentials": {"api_key": "k"}}).encode() if with_values else None
    return resource, payload


def _app_dsl(server_id: str, credential_id: str) -> bytes:
    nodes = [
        {"id": "mcp", "data": {"type": "tool", "provider_type": "mcp", "provider_id": "kb-search"}},
        {"id": "legacy-mcp", "data": {"type": "tool", "provider_type": "mcp", "provider_id": server_id}},
        {
            "id": "google",
            "data": {"type": "tool", "provider_type": "builtin", "provider_id": GOOGLE, "credential_id": credential_id},
        },
        {"id": "agent", "data": {"type": "agent-v2", "agent_binding": {"package_ref": "agent_1"}}},
    ]
    soul = {
        "env": {"secret_refs": [{"name": "API_TOKEN"}]},
        "tools": {
            "dify_tools": [
                {
                    "provider_type": "plugin",
                    "plugin_id": "langgenius/google",
                    "provider": "google",
                    "tool_name": "search",
                    "credential_type": "unauthorized",
                    "credential_ref": None,
                },
                {"provider_type": "mcp", "provider_id": "kb-search", "credential_type": "unauthorized"},
            ]
        },
    }
    document = {
        "version": "0.6.0",
        "kind": "app",
        "app": {"name": "检索流程", "mode": "workflow"},
        "workflow": {"graph": {"nodes": nodes}},
        "agent_packages": {"agent_1": {"soul": soul}},
    }
    return yaml.dump(document, allow_unicode=True).encode()


def _package(*, with_secrets: bool) -> tuple[PackageReader, str, str, str]:
    server_id, credential_id, app_id = new_id(), new_id(), new_id()
    manifest = Manifest(
        source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 11, 8)),
        options=PackageOptions(version=ExportVersion.DRAFT, include_secrets=with_secrets),
    )
    writer = PackageWriter(manifest)
    writer.add_resource(
        PackageResource(
            key=f"app:{app_id}",
            type=ResourceType.APP,
            id=app_id,
            name="检索流程",
            selected=True,
            depends_on=[f"mcp:{server_id}", f"tool_credential:{credential_id}"],
            meta={
                "mode": "workflow",
                "agent_souls": {
                    "agent_1": {
                        "tool_credentials": [
                            {"provider": GOOGLE, "tool_name": "search", "credential_id": credential_id}
                        ],
                        **({"env_secrets": {"API_TOKEN": "s3cr3t"}} if with_secrets else {}),
                    }
                },
            },
        ),
        "app.yml",
        _app_dsl(server_id, credential_id),
    )
    mcp, mcp_payload = _mcp_resource(with_secrets=with_secrets, server_id=server_id)
    writer.add_resource(mcp, "provider.json", mcp_payload)
    credential, credential_payload = _credential_resource(credential_id, with_values=with_secrets)
    writer.add_resource(credential, "credential.json" if credential_payload else None, credential_payload)
    return PackageReader.open(writer.build()), app_id, server_id, credential_id


class RecordingDsl:
    imported: list[dict[str, object]] = []
    tenant_id = ""

    def __init__(self, session: Session) -> None:
        self._session = session

    def import_app(self, *, yaml_content, name=None, app_id=None, import_app_id=None, **_upstream_kwargs):
        data = yaml.safe_load(yaml_content)
        target_id = app_id or import_app_id or new_id()
        if app_id is None:
            make_app(self._session, self.tenant_id, name=name or data["app"]["name"], app_id=target_id)
        RecordingDsl.imported.append(data)
        return SimpleNamespace(id=new_id(), status=ImportStatus.COMPLETED, app_id=target_id, warnings=[], error="")

    @staticmethod
    def decrypt_dataset_id(value: str, *_args: object) -> str | None:
        return value


class FakeMcpService:
    """``MCPToolManageService`` without encryption or network: rows in, calls recorded."""

    created: list[dict[str, object]] = []
    connected: list[str] = []

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_provider(self, *, tenant_id, name, server_url, user_id, server_identifier, configuration, **kwargs):
        FakeMcpService.created.append(
            {"name": name, "server_url": server_url, "server_identifier": server_identifier, **kwargs}
        )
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
    def reconnect_with_url(*, server_url, **_connection):
        FakeMcpService.connected.append(server_url)
        return SimpleNamespace(authed=True, tools=json.dumps([{"name": "search", "description": ""}]))


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session):
    RecordingDsl.imported = []
    FakeMcpService.created, FakeMcpService.connected = [], []
    monkeypatch.setattr(importer_module, "AppDslService", RecordingDsl)
    monkeypatch.setattr(importer_module, "MCPToolManageService", FakeMcpService)
    added: list[dict[str, object]] = []

    def add_builtin_tool_provider(*, tenant_id, provider, credentials, name, api_type, **_upstream_kwargs):
        credential_id = new_id()
        added.append({"provider": provider, "credentials": credentials, "name": name, "type": api_type})
        insert(
            sqlite_session,
            BuiltinToolProvider,
            id=credential_id,
            name=name or "API KEY 1",
            tenant_id=tenant_id,
            user_id=new_id(),
            provider=provider,
            encrypted_credentials=json.dumps(credentials),
            is_default=False,
            credential_type=str(api_type),
            expires_at=-1,
            visibility="all_team_members",
            created_at=datetime(2026, 11, 8),
            updated_at=datetime(2026, 11, 8),
        )
        sqlite_session.commit()
        return {"result": "success", "id": credential_id}

    def set_default_provider(*, id, **_scope):
        sqlite_session.execute(
            sa.update(BuiltinToolProvider).where(BuiltinToolProvider.id == id).values(is_default=True)
        )
        sqlite_session.commit()

    monkeypatch.setattr(
        importer_module.BuiltinToolManageService, "add_builtin_tool_provider", staticmethod(add_builtin_tool_provider)
    )
    monkeypatch.setattr(
        importer_module.BuiltinToolManageService, "set_default_provider", staticmethod(set_default_provider)
    )
    return added


def _run(
    target: str, admin: str, reader: PackageReader, settings: dict[str, dict[str, object]] | None = None
) -> tuple[ImportOutcome, list[str]]:
    lines: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(settings=settings or {}),
        log=lambda level, message, _key: lines.append(f"{level.value}: {message}"),
    ).run()
    return outcome, lines


def test_a_fresh_environment_gets_the_server_the_credential_and_the_wiring(
    sqlite_session: Session, upstream: list[dict[str, object]]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, app_id, server_id, credential_id = _package(with_secrets=True)

    outcome, lines = _run(target, admin, reader)

    assert [(item.type, item.action) for item in outcome.results] == [
        ("mcp", CREATED),
        ("tool_credential", CREATED),
        ("app", CREATED),
    ], lines
    server = sqlite_session.scalar(select(MCPToolProvider).where(MCPToolProvider.tenant_id == target))
    assert server is not None
    assert server.server_identifier == "kb-search"
    # Connected once after creation, so the nodes calling it have its tools.
    assert (server.authed, json.loads(server.tools)[0]["name"]) == (True, "search")
    assert FakeMcpService.created[0]["headers"] == {"Authorization": "Bearer t"}
    credential = sqlite_session.scalar(select(BuiltinToolProvider).where(BuiltinToolProvider.tenant_id == target))
    assert credential is not None
    assert (credential.name, credential.is_default) == ("API KEY 1", True)
    assert upstream[0]["credentials"] == {"api_key": "k"}

    dsl = RecordingDsl.imported[0]
    nodes = {node["id"]: node["data"] for node in dsl["workflow"]["graph"]["nodes"]}
    assert nodes["mcp"]["provider_id"] == "kb-search"
    assert nodes["legacy-mcp"]["provider_id"] == "kb-search"
    assert nodes["google"]["credential_id"] == credential.id
    soul = dsl["agent_packages"]["agent_1"]["soul"]
    google = soul["tools"]["dify_tools"][0]
    assert google["credential_ref"] == {"type": "provider", "id": credential.id, "provider": GOOGLE}
    assert google["credential_type"] == "api-key"
    assert soul["env"]["secret_refs"][0]["value"] == "s3cr3t"

    sqlite_session.expire_all()
    lineage = {
        (row.resource_type, row.source_id): row.target_id
        for row in sqlite_session.scalars(select(MigrationResourceMap).where(MigrationResourceMap.tenant_id == target))
    }
    assert lineage == {
        ("mcp", server_id): server.id,
        ("tool_credential", credential_id): credential.id,
        ("app", app_id): app_id,
    }


@pytest.mark.usefixtures("upstream")
def test_without_secrets_the_url_comes_from_the_plan_and_existing_credentials_are_reused(
    sqlite_session: Session,
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    here = make_tool_credential(sqlite_session, target, name="本环境的", is_default=True)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, _app_id, server_id, credential_id = _package(with_secrets=False)

    outcome, lines = _run(
        target,
        admin,
        reader,
        settings={
            f"mcp:{server_id}": {"server_url": "https://mcp.prod.internal/mcp", "headers": {"Authorization": "x"}}
        },
    )

    actions = {item.type: item.action for item in outcome.results}
    assert actions == {"mcp": CREATED, "tool_credential": "skipped", "app": CREATED}, lines
    assert FakeMcpService.created[0]["server_url"] == "https://mcp.prod.internal/mcp"
    assert FakeMcpService.connected == ["https://mcp.prod.internal/mcp"]
    dsl = RecordingDsl.imported[0]
    nodes = {node["id"]: node["data"] for node in dsl["workflow"]["graph"]["nodes"]}
    # The credential this workspace already has for the tool is the one the references now name.
    assert nodes["google"]["credential_id"] == here
    assert dsl["agent_packages"]["agent_1"]["soul"]["tools"]["dify_tools"][0]["credential_ref"]["id"] == here


@pytest.mark.usefixtures("upstream")
def test_an_mcp_server_with_no_url_anywhere_fails_with_what_to_do(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, *_ = _package(with_secrets=False)

    outcome, _lines = _run(target, admin, reader)

    failed = next(item for item in outcome.results if item.type == "mcp")
    assert failed.action == "failed"
    assert "请在导入计划里填写" in failed.message
    # The app still imports; its MCP reference is left as the source had it.
    assert next(item for item in outcome.results if item.type == "app").action == CREATED


# -- plan ------------------------------------------------------------------------------------------


def test_the_plan_asks_for_what_the_package_lacks(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    sqlite_session.commit()
    reader, _app_id, server_id, credential_id = _package(with_secrets=False)

    plan = analyze(sqlite_session, tenant_id=target, manifest=reader.manifest)

    resources = {item["key"]: item for item in plan["resources"]}
    mcp = resources[f"mcp:{server_id}"]
    assert mcp["inputs"] == {"server_url": "required", "headers": ["Authorization"]}
    assert mcp["suggested"] == CREATE
    credential = resources[f"tool_credential:{credential_id}"]
    # Nothing to create it from, nothing here to reuse: reported, and left to authorise by hand.
    assert credential["allowed"] == [SKIP]
    assert any("需在「工具」中授权" in note for note in credential["notes"])


def test_a_tool_authorised_here_under_another_name_is_reused(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    other = make_tool_credential(sqlite_session, target, name="别的名字")
    sqlite_session.commit()
    resource, _payload = _credential_resource(new_id(), with_values=True)
    resource.path = "resources/tool_credential/x/credential.json"

    match = Matcher(sqlite_session, tenant_id=target, source_tenant_id=SOURCE_TENANT).match(resource)

    assert match is not None
    assert (match.by, match.target_id) == ("provider", other)
    assert allowed_strategies(resource, match) == [SKIP, COPY]
    assert suggested_strategy(resource, match) == SKIP


def test_an_mcp_server_is_the_same_server_by_identifier(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    existing = make_mcp_provider(sqlite_session, target, name="改过名的检索", server_identifier="kb-search")
    sqlite_session.commit()
    resource, _payload = _mcp_resource(with_secrets=True, server_id=new_id())

    match = Matcher(sqlite_session, tenant_id=target, source_tenant_id=SOURCE_TENANT).match(resource)

    assert match is not None
    assert (match.by, match.target_id) == ("id", existing)
    assert suggested_strategy(resource, match) == SKIP


# -- settings --------------------------------------------------------------------------------------


def test_typed_in_settings_are_checked_and_stored_encrypted(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        service_module,
        "encrypter",
        SimpleNamespace(
            encrypt_token=lambda _tenant, value: f"enc:{value}", decrypt_token=lambda _tenant, value: value[4:]
        ),
    )
    planned = {
        "mcp:1": {"name": "知识检索", "inputs": {"server_url": "required", "headers": ["Authorization"]}},
        "app:2": {"name": "检索流程", "inputs": {}},
    }
    sealed = _seal_settings(
        "tenant",
        planned,
        {
            "mcp:1": {"server_url": " https://mcp.internal/mcp ", "headers": {"Authorization": "t", "X-Other": "no"}},
            "app:2": {"server_url": "https://ignored"},
        },
    )
    assert sealed == {"mcp:1": {"server_url": "enc:https://mcp.internal/mcp", "headers": {"Authorization": "enc:t"}}}
    assert _open_settings("tenant", sealed) == {
        "mcp:1": {"server_url": "https://mcp.internal/mcp", "headers": {"Authorization": "t"}}
    }
    with pytest.raises(MigrationError) as raised:
        _seal_settings("tenant", planned, {"mcp:1": {"server_url": "ftp://mcp.internal"}})
    assert raised.value.code == "invalid_setting"
