"""A custom (API) tool's key, when the package was exported without secrets.

The tool's provider travels with the apps and agents that call it, its key only with secrets.
Without one the import plan asks for it, the way it asks for an MCP server's headers and a model
credential's API key, so the tool works in the new environment straight away instead of failing
until somebody finds it under 「工具 → 自定义」.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.tools import ApiToolProvider
from staffos.migration import exporter as exporter_module
from staffos.migration import importer as importer_module
from staffos.migration.exporter import Exporter
from staffos.migration.importer import CREATED, Importer, ImportOptions, ImportOutcome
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
from tests.unit_tests.staffos.migration.support import make_account, make_api_tool, make_tenant, new_id

KEYED = {
    "auth_type": "api_key",
    "api_key_header": "X-Api-Key",
    "api_key_header_prefix": "no_prefix",
    "api_key_value": "weather-key",
}


@pytest.mark.parametrize("include_secrets", [False, True])
def test_the_export_names_the_key_it_leaves_out(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch, include_secrets: bool
):
    tenant = make_tenant(sqlite_session)
    tool = make_api_tool(sqlite_session, tenant, name="天气服务")
    sqlite_session.commit()

    class Tools:
        @staticmethod
        def user_get_api_provider(*, provider, tenant_id, mask):
            assert (provider, tenant_id, mask) == ("天气服务", tenant, False)
            return {"schema_type": "openapi", "schema": "{}", "icon": {}, "credentials": dict(KEYED)}

    monkeypatch.setattr(exporter_module, "ToolManager", Tools)
    lines: list[str] = []
    result = Exporter(
        tenant_id=tenant,
        version=ExportVersion.DRAFT,
        include_secrets=include_secrets,
        log=lambda level, message, _key: lines.append(f"{level.value}: {message}"),
    ).export([resource_key(ResourceType.API_TOOL, tool)])

    reader = PackageReader.open(result.payload)
    (resource,) = reader.manifest.resources
    document = json.loads(reader.read_resource(resource))
    if include_secrets:
        assert document["credentials"] == KEYED
        assert "missing_secrets" not in resource.meta
        assert not [line for line in lines if "鉴权密钥" in line], lines
    else:
        assert "api_key_value" not in document["credentials"]
        assert resource.meta["missing_secrets"] == ["api_key_value"]
        assert any("自定义工具「天气服务」的鉴权密钥（api_key_value）未随包导出" in line for line in lines), lines


def _package(meta: dict[str, object]) -> tuple[PackageReader, str]:
    tool_id = new_id()
    manifest = Manifest(
        source=PackageSource(tenant_id="source-tenant", exported_at=datetime(2026, 11, 9)),
        options=PackageOptions(version=ExportVersion.DRAFT, include_secrets=False),
    )
    writer = PackageWriter(manifest)
    public = {key: value for key, value in KEYED.items() if key != "api_key_value"}
    writer.add_resource(
        PackageResource(
            key=f"api_tool:{tool_id}",
            type=ResourceType.API_TOOL,
            id=tool_id,
            name="天气服务",
            selected=True,
            meta={"provider_name": "天气服务", **meta},
        ),
        "provider.json",
        json.dumps({"name": "天气服务", "schema_type": "openapi", "schema": "{}", "credentials": public}).encode(),
    )
    return PackageReader.open(writer.build()), tool_id


def test_the_plan_asks_for_the_key(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    sqlite_session.commit()
    reader, tool_id = _package({"credentials_included": False, "missing_secrets": ["api_key_value"]})

    (row,) = analyze(sqlite_session, tenant_id=target, manifest=reader.manifest)["resources"]

    assert row["key"] == f"api_tool:{tool_id}"
    assert row["inputs"] == {"credentials": ["api_key_value"]}
    assert any("请在下方填写" in note for note in row["notes"]), row["notes"]


def test_an_older_package_still_says_the_key_must_be_typed_in_later(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    sqlite_session.commit()
    reader, _tool_id = _package({"credentials_included": False})

    (row,) = analyze(sqlite_session, tenant_id=target, manifest=reader.manifest)["resources"]

    assert row["inputs"] == {}
    assert any("新建后需在目标环境重新填写" in note for note in row["notes"]), row["notes"]


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    class Tools:
        @staticmethod
        def create_api_tool_provider(*, tenant_id, provider_name, credentials, **_rest):
            calls.append({"name": provider_name, "credentials": credentials})
            make_api_tool(sqlite_session, tenant_id, name=provider_name)
            sqlite_session.commit()

    monkeypatch.setattr(importer_module, "ApiToolManageService", Tools)
    return calls


def _run(target: str, admin: str, reader: PackageReader, settings: dict) -> tuple[ImportOutcome, list[str]]:
    lines: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(settings=settings),
        log=lambda level, message, _key: lines.append(f"{level.value}: {message}"),
    ).run()
    return outcome, lines


@pytest.mark.parametrize("typed", ["typed-key", ""])
def test_the_typed_in_key_goes_into_the_new_tool(sqlite_session: Session, created: list[dict[str, object]], typed: str):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    reader, tool_id = _package({"credentials_included": False, "missing_secrets": ["api_key_value"]})
    key = f"api_tool:{tool_id}"

    outcome, lines = _run(target, admin, reader, {key: {"credentials": {"api_key_value": typed}}} if typed else {})

    assert [(item.type, item.action) for item in outcome.results] == [("api_tool", CREATED)], lines
    assert sqlite_session.scalar(select(ApiToolProvider.name).where(ApiToolProvider.tenant_id == target)) == "天气服务"
    (call,) = created
    warned = [line for line in lines if "缺少鉴权密钥" in line]
    if typed:
        assert call["credentials"] == {**KEYED, "api_key_value": "typed-key"}
        assert not warned, lines
    else:
        assert "api_key_value" not in call["credentials"]
        assert warned, lines
