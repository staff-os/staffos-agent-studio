"""The cascade: an app that calls a workflow tool that runs another app.

Upstream's DSL engine is replaced with a recorder here -- it needs the plugin daemon and a full
workflow runtime -- so what is under test is the orchestration around it: dependency order, ids
kept where free and replaced where not, a tool renamed around a name already taken, and the
dependent app's DSL rewritten to call what the earlier steps produced.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.enums import ApiTokenType
from models.model import ApiToken, App, AppModelConfig
from models.tools import WorkflowToolProvider
from services.entities.dsl_entities import ImportStatus
from staffos.migration import importer as importer_module
from staffos.migration.importer import COPIED, CREATED, OVERWRITTEN, Importer, ImportOptions
from staffos.migration.matching import COPY, OVERWRITE, SKIP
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
)
from tests.unit_tests.staffos.migration.support import (
    make_account,
    make_app,
    make_dataset,
    make_tenant,
    make_workflow,
    make_workflow_tool,
    new_id,
)

SOURCE_TENANT = "source-tenant"


def _dsl(name: str, nodes: list[dict[str, object]]) -> bytes:
    document = {
        "version": "0.6.0",
        "kind": "app",
        "app": {"name": name, "mode": "workflow"},
        "workflow": {"graph": {"nodes": nodes}},
    }
    return yaml.dump(document, allow_unicode=True).encode()


def _package(tool_app_id: str, tool_id: str, caller_id: str) -> PackageReader:
    manifest = Manifest(
        source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 10, 22)),
        options=PackageOptions(version=ExportVersion.DRAFT),
    )
    writer = PackageWriter(manifest)
    writer.add_resource(
        PackageResource(
            key=f"app:{caller_id}",
            type=ResourceType.APP,
            id=caller_id,
            name="报销流程",
            selected=True,
            depends_on=[f"workflow_tool:{tool_id}"],
            meta={"mode": "workflow"},
        ),
        "app.yml",
        _dsl(
            "报销流程",
            [
                {
                    "id": "1",
                    "data": {
                        "type": "tool",
                        "provider_type": "workflow",
                        "provider_id": tool_id,
                        "provider_name": "lookup",
                        "tool_name": "lookup",
                    },
                }
            ],
        ),
    )
    writer.add_resource(
        PackageResource(
            key=f"workflow_tool:{tool_id}",
            type=ResourceType.WORKFLOW_TOOL,
            id=tool_id,
            name="查询",
            depends_on=[f"app:{tool_app_id}"],
            meta={"app_id": tool_app_id, "tool_name": "lookup", "label": "查询", "parameters": []},
        ),
    )
    writer.add_resource(
        PackageResource(
            key=f"app:{tool_app_id}",
            type=ResourceType.APP,
            id=tool_app_id,
            name="查询子流程",
            meta={"mode": "workflow"},
        ),
        "app.yml",
        _dsl("查询子流程", []),
    )
    return PackageReader.open(writer.build())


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
        RecordingDsl.imported.append({"id": target_id, "kept_id": import_app_id, "data": data})
        return SimpleNamespace(id=new_id(), status=ImportStatus.COMPLETED, app_id=target_id, warnings=[], error="")

    @staticmethod
    def decrypt_dataset_id(value: str, *_args: object) -> str | None:
        return value


class PublishingWorkflowService:
    published: list[str] = []

    def publish_workflow(self, *, app_model, **_upstream_kwargs):
        PublishingWorkflowService.published.append(app_model.id)
        return SimpleNamespace(id=new_id())


@pytest.mark.parametrize(
    ("mode", "matches_by_id", "strategy", "expected"),
    [
        ("workflow", True, OVERWRITE, OVERWRITTEN),
        ("chat", True, OVERWRITE, OVERWRITTEN),
        ("workflow", True, COPY, COPIED),
        ("workflow", False, COPY, COPIED),
    ],
)
@pytest.mark.usefixtures("upstream")
def test_app_key_migration_respects_the_target_and_existing_bindings(
    sqlite_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    matches_by_id: bool,
    strategy: str,
    expected: str,
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    RecordingDsl.tenant_id = target
    app_name = "报销流程"
    target_app = make_app(sqlite_session, target, name=app_name, mode=mode)
    other = make_tenant(sqlite_session)
    other_app = make_app(sqlite_session, other)
    existing_key = "app-existing-key-fixture"
    migrated_key = "app-migrated-key-fixture"
    occupied_key = "app-occupied-key-fixture"
    sqlite_session.add_all(
        [
            ApiToken(app_id=target_app, tenant_id=target, token=existing_key, type=ApiTokenType.APP),
            ApiToken(app_id=other_app, tenant_id=other, token=occupied_key, type=ApiTokenType.APP),
        ]
    )
    if strategy == OVERWRITE:
        if mode == "workflow":
            make_workflow(sqlite_session, target, target_app, {"nodes": []})
        else:
            app = sqlite_session.get(App, target_app)
            assert app is not None
            config = AppModelConfig(app_id=target_app, opening_statement="原开场白")
            sqlite_session.add(config)
            sqlite_session.flush()
            app.app_model_config_id = config.id
        monkeypatch.setattr(
            importer_module.Exporter,
            "export",
            lambda _self, *_args, **_kwargs: SimpleNamespace(payload=b"backup", failed=[]),
        )
    sqlite_session.commit()

    source_app = target_app if matches_by_id else new_id()
    key = f"app:{source_app}"
    writer = PackageWriter(
        Manifest(
            source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 11, 26)),
            options=PackageOptions(version=ExportVersion.DRAFT, include_secrets=True),
        )
    )
    digest = writer.add_file(
        name="app-api-keys.json",
        payload=json.dumps([migrated_key, occupied_key]).encode(),
        mime_type="application/json",
    )
    dsl = (
        _dsl(app_name, [])
        if mode == "workflow"
        else yaml.safe_dump(
            {"app": {"name": app_name, "mode": mode}, "model_config": {"opening_statement": "您好"}}, allow_unicode=True
        ).encode()
    )
    writer.add_resource(
        PackageResource(
            key=key,
            type=ResourceType.APP,
            id=source_app,
            name=app_name,
            selected=True,
            meta={"mode": mode},
            app_api_keys_file=digest,
        ),
        "app.yml",
        dsl,
    )
    reader = PackageReader.open(writer.build())
    logs: list[str] = []
    for _ in range(2 if strategy == OVERWRITE else 1):
        (result,) = (
            Importer(
                tenant_id=target,
                account_id=admin,
                task_id=new_id(),
                reader=reader,
                options=ImportOptions(strategies={key: strategy}, confirmed_overwrites={key: target_app}),
                log=lambda _level, message, _key: logs.append(message),
            )
            .run()
            .results
        )
        assert result.action == expected, logs
        rows = sqlite_session.execute(select(ApiToken.token, ApiToken.app_id)).all()
        expected_bindings = [(existing_key, target_app), (occupied_key, other_app)]
        if strategy == OVERWRITE or not matches_by_id:
            expected_bindings.append((migrated_key, result.target_id))
            assert any("在目标环境中已被占用" in log for log in logs), logs
        assert sorted(rows) == sorted(expected_bindings)
    assert all(token not in log for token in (migrated_key, occupied_key, existing_key) for log in logs)


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session):
    RecordingDsl.imported = []
    PublishingWorkflowService.published = []
    monkeypatch.setattr(importer_module, "AppDslService", RecordingDsl)
    monkeypatch.setattr(importer_module, "WorkflowService", PublishingWorkflowService)

    def create_workflow_tool(
        *, user_id, tenant_id, workflow_app_id, name, label, icon, description, import_id="", **_upstream_kwargs
    ):
        session = sqlite_session
        tool_id = import_id or new_id()
        session.add(
            WorkflowToolProvider(
                name=name,
                label=label,
                icon=json.dumps(icon),
                app_id=workflow_app_id,
                user_id=user_id,
                tenant_id=tenant_id,
                description=description,
                parameter_configuration="[]",
                version="1",
            )
        )
        session.flush()
        session.execute(
            WorkflowToolProvider.__table__.update()
            .where(WorkflowToolProvider.app_id == workflow_app_id)
            .values(id=tool_id)
        )
        session.commit()

    monkeypatch.setattr(
        importer_module.WorkflowToolManageService, "create_workflow_tool", staticmethod(create_workflow_tool)
    )


@pytest.mark.usefixtures("upstream")
def test_the_caller_is_rewritten_to_call_what_was_created(sqlite_session: Session):
    tool_app_id, tool_id, caller_id = new_id(), new_id(), new_id()
    # Another workspace on the same server already uses the tool app's id and the tool's id, so
    # neither can be kept; and this workspace already has a tool called "lookup".
    other = make_tenant(sqlite_session)
    make_app(sqlite_session, other, app_id=tool_app_id)
    make_workflow_tool(sqlite_session, other, make_app(sqlite_session, other), name="taken")
    sqlite_session.execute(
        WorkflowToolProvider.__table__.update().where(WorkflowToolProvider.name == "taken").values(id=tool_id)
    )
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    make_workflow_tool(sqlite_session, target, make_app(sqlite_session, target, name="已有应用"), name="lookup")
    sqlite_session.commit()
    RecordingDsl.tenant_id = target

    lines: list[tuple[str, str]] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=_package(tool_app_id, tool_id, caller_id),
        options=ImportOptions(),
        log=lambda level, message, _key: lines.append((level.value, message)),
    ).run()

    results = {item.key: item for item in outcome.results}
    assert all(item.action == CREATED for item in outcome.results), lines
    # Order: the tool's app, then the tool, then its caller.
    assert [entry["data"]["app"]["name"] for entry in RecordingDsl.imported] == ["查询子流程", "报销流程"]

    new_tool_app = results[f"app:{tool_app_id}"].target_id
    assert new_tool_app != tool_app_id
    # A draft package publishes nothing -- except a new app a workflow tool needs to run.
    assert PublishingWorkflowService.published == [new_tool_app]

    new_tool = sqlite_session.scalar(select(WorkflowToolProvider).where(WorkflowToolProvider.app_id == new_tool_app))
    assert new_tool is not None
    assert new_tool.id != tool_id
    assert new_tool.name == "lookup_2"

    caller = RecordingDsl.imported[1]
    assert caller["kept_id"] == caller_id
    node = caller["data"]["workflow"]["graph"]["nodes"][0]["data"]
    assert (node["provider_id"], node["provider_name"]) == (new_tool.id, "lookup_2")
    assert node["tool_name"] == "lookup_2"

    sqlite_session.expire_all()
    lineage = {
        (row.resource_type, row.source_id): row.target_id
        for row in sqlite_session.scalars(select(MigrationResourceMap).where(MigrationResourceMap.tenant_id == target))
    }
    assert lineage == {
        ("app", tool_app_id): new_tool_app,
        ("workflow_tool", tool_id): new_tool.id,
        ("app", caller_id): caller_id,
    }
    assert sqlite_session.get(App, caller_id) is not None


@pytest.mark.usefixtures("upstream")
def test_overwriting_keeps_what_wires_the_app_to_this_environment(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    app_id = make_app(sqlite_session, target, name="报销流程")
    make_workflow(sqlite_session, target, app_id, {"nodes": []})
    dataset_here = make_dataset(sqlite_session, target, name="制度库")
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    # The draft as upstream reads it back, secrets decrypted -- the encrypter needs tenant keys
    # the unit-test database does not have.
    current = {
        "environment_variables": [{"id": "v1", "name": "API_KEY", "value_type": "secret", "value": "sk-live"}],
        "graph": {
            "nodes": [
                {"id": "search", "data": {"type": "tool", "provider_id": "p", "credential_id": "cred-1"}},
                {"id": "kr", "data": {"type": "knowledge-retrieval", "dataset_ids": [dataset_here]}},
            ]
        },
    }
    monkeypatch.setattr(importer_module.Workflow, "to_dict", lambda _self, **_upstream_kwargs: current)
    # The pre-overwrite backup runs upstream's real export, which needs the full app; the backup
    # itself is covered end to end in test_service.py.
    monkeypatch.setattr(
        importer_module.Exporter,
        "export",
        lambda _self, *_args, **_kwargs: SimpleNamespace(payload=b"backup", failed=[]),
    )

    manifest = Manifest(
        source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 10, 22)),
        options=PackageOptions(version=ExportVersion.DRAFT),
    )
    writer = PackageWriter(manifest)
    document = {
        "version": "0.6.0",
        "kind": "app",
        "app": {"name": "报销流程", "mode": "workflow"},
        "workflow": {
            "environment_variables": [{"id": "v1", "name": "API_KEY", "value_type": "secret", "value": ""}],
            "graph": {
                "nodes": [
                    {"id": "search", "data": {"type": "tool", "provider_id": "p"}},
                    {"id": "kr", "data": {"type": "knowledge-retrieval", "dataset_ids": ["not-here"]}},
                ]
            },
        },
    }
    writer.add_resource(
        PackageResource(
            key=f"app:{app_id}",
            type=ResourceType.APP,
            id=app_id,
            name="报销流程",
            selected=True,
            meta={"mode": "workflow"},
        ),
        "app.yml",
        yaml.dump(document, allow_unicode=True).encode(),
    )

    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=PackageReader.open(writer.build()),
        options=ImportOptions(confirmed_overwrites={f"app:{app_id}": app_id}),
        log=lambda *_args: None,
        on_backup=lambda _payload: None,
    ).run()

    assert [item.action for item in outcome.results] == ["overwritten"]
    sent = RecordingDsl.imported[0]["data"]["workflow"]
    nodes = {node["id"]: node["data"] for node in sent["graph"]["nodes"]}
    assert sent["environment_variables"][0]["value"] == "sk-live"
    assert nodes["search"]["credential_id"] == "cred-1"
    assert nodes["kr"]["dataset_ids"] == [dataset_here]


@pytest.mark.usefixtures("upstream")
def test_an_unconfirmed_overwrite_becomes_a_copy(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    tool_app_id, tool_id, caller_id = new_id(), new_id(), new_id()
    make_app(sqlite_session, target, name="报销流程", app_id=caller_id)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target

    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=_package(tool_app_id, tool_id, caller_id),
        options=ImportOptions(strategies={f"app:{caller_id}": "overwrite"}),
        log=lambda *_args: None,
    ).run()

    caller = next(item for item in outcome.results if item.key == f"app:{caller_id}")
    assert caller.action == "copied"
    assert caller.target_id != caller_id


@pytest.mark.usefixtures("upstream")
def test_a_draft_update_leaves_the_workflow_tool_serving_the_live_version(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    tool_app_id, tool_id, caller_id = new_id(), new_id(), new_id()
    # The tool's app already lives here, with its tool, from an earlier import.
    make_app(sqlite_session, target, name="查询子流程", app_id=tool_app_id)
    existing_tool = make_workflow_tool(sqlite_session, target, tool_app_id, name="lookup")
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    updated: list[str] = []
    monkeypatch.setattr(
        importer_module.WorkflowToolManageService,
        "update_workflow_tool",
        staticmethod(lambda **kwargs: updated.append(kwargs["workflow_tool_id"])),
    )
    monkeypatch.setattr(
        importer_module.Exporter,
        "export",
        lambda _self, *_args, **_kwargs: SimpleNamespace(payload=b"backup", failed=[]),
    )

    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=_package(tool_app_id, tool_id, caller_id),
        options=ImportOptions(confirmed_overwrites={f"app:{tool_app_id}": tool_app_id}),
        log=lambda *_args: None,
        on_backup=lambda _payload: None,
    ).run()

    results = {item.key: item for item in outcome.results}
    assert results[f"app:{tool_app_id}"].action == "overwritten"
    assert (results[f"workflow_tool:{tool_id}"].action, results[f"workflow_tool:{tool_id}"].target_id) == (
        "skipped",
        existing_tool,
    )
    assert updated == []
    assert PublishingWorkflowService.published == []
    # The caller still calls the tool that is here.
    node = RecordingDsl.imported[-1]["data"]["workflow"]["graph"]["nodes"][0]["data"]
    assert (node["provider_id"], node["provider_name"]) == (existing_tool, "lookup")


@pytest.mark.usefixtures("upstream")
@pytest.mark.parametrize("count", [1, 2])
def test_cyclic_tools_reserve_ids_before_import_and_keep_lineage_on_copy(sqlite_session: Session, count: int):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    source = make_tenant(sqlite_session)
    app_ids = [make_app(sqlite_session, source, name=f"cycle-{i}") for i in range(count)]
    tool_ids = [
        make_workflow_tool(sqlite_session, source, app_id, name=f"source-{i}") for i, app_id in enumerate(app_ids)
    ]
    make_workflow_tool(sqlite_session, target, make_app(sqlite_session, target), name="lookup")
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    writer = PackageWriter(
        Manifest(
            source=PackageSource(tenant_id=source, exported_at=datetime(2026, 12, 1)),
            options=PackageOptions(version=ExportVersion.DRAFT),
        )
    )
    for i, (app_id, tool_id) in enumerate(zip(app_ids, tool_ids, strict=True)):
        called = tool_ids[(i + 1) % count]
        writer.add_resource(
            PackageResource(
                key=f"app:{app_id}",
                type=ResourceType.APP,
                id=app_id,
                name=f"cycle-{i}",
                depends_on=[f"workflow_tool:{called}"],
                meta={"mode": "workflow"},
            ),
            "app.yml",
            _dsl(
                f"cycle-{i}",
                [
                    {
                        "id": "call",
                        "data": {
                            "type": "tool",
                            "provider_type": "workflow",
                            "provider_id": called,
                            "provider_name": "lookup",
                            "tool_name": "lookup",
                        },
                    }
                ],
            ),
        )
        writer.add_resource(
            PackageResource(
                key=f"workflow_tool:{tool_id}",
                type=ResourceType.WORKFLOW_TOOL,
                id=tool_id,
                name="查询",
                depends_on=[f"app:{app_id}"],
                meta={"app_id": app_id, "tool_name": "lookup", "parameters": []},
            )
        )
    payload = writer.build()

    def run(strategy: str | None = None):
        return Importer(
            tenant_id=target,
            account_id=admin,
            task_id=new_id(),
            reader=PackageReader.open(payload),
            options=ImportOptions(strategies={f"app:{app_id}": strategy for app_id in app_ids} if strategy else {}),
            log=lambda *_args: None,
        ).run()

    first = run()
    assert first.counts["failed"] == 0
    assert first.counts["created"] == count * 2
    original_targets = {item.key: item.target_id for item in first.results}
    for imported in RecordingDsl.imported:
        node = imported["data"]["workflow"]["graph"]["nodes"][0]["data"]
        tool = sqlite_session.get(WorkflowToolProvider, node["provider_id"])
        assert tool is not None
        assert tool.tenant_id == target
        assert node["tool_name"] == tool.name
        assert tool.app_id in {item["id"] for item in RecordingDsl.imported}
        assert node["provider_id"] not in tool_ids
    repeated = run(SKIP)
    assert repeated.counts["created"] == 0
    assert {item.key: item.target_id for item in repeated.results} == original_targets
    RecordingDsl.imported = []
    copied = run(COPY)
    assert copied.counts["failed"] == 0
    assert copied.counts["copied"] == count * 2
    copied_apps = {item["id"] for item in RecordingDsl.imported}
    for imported in RecordingDsl.imported:
        node = imported["data"]["workflow"]["graph"]["nodes"][0]["data"]
        tool = sqlite_session.get(WorkflowToolProvider, node["provider_id"])
        assert tool.app_id in copied_apps
        assert node["tool_name"] == tool.name
    assert {item.key: item.target_id for item in run(SKIP).results} == original_targets
