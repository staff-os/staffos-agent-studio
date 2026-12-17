"""Model credentials travel with the apps and agents whose models run with them.

A brand-new environment has no model configured, so every LLM node and every Agent fails on its
first call. The closure pulls in the credential each selected model runs with -- the custom
model's own, else the provider's -- the export carries its plain fields always and its secrets
only when asked, the plan asks for the secrets it lacks, and the import saves it through
upstream's service before anything that calls the model. That service validates by calling the
model and encrypts with tenant keys, so it is faked here.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy.orm import Session

from constants import HIDDEN_VALUE
from services.entities.dsl_entities import ImportStatus
from services.errors.app_model_config import ProviderNotFoundError
from staffos.migration import exporter as exporter_module
from staffos.migration import importer as importer_module
from staffos.migration import service as service_module
from staffos.migration.catalog import SourceCatalog
from staffos.migration.exporter import Exporter
from staffos.migration.importer import CREATED, OVERWRITTEN, Importer, ImportOptions, ImportOutcome
from staffos.migration.matching import COPY, CREATE, OVERWRITE, SKIP, Matcher, allowed_strategies, suggested_strategy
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
from staffos.migration.refs import ModelRef, collect
from staffos.migration.service import _open_settings, _seal_settings
from tests.unit_tests.staffos.migration.support import (
    make_account,
    make_app,
    make_custom_model_credential,
    make_provider_credential,
    make_tenant,
    make_workflow,
    new_id,
)

OPENAI = "langgenius/openai/openai"
COMPATIBLE = "langgenius/openai_api_compatible/openai_api_compatible"
SOURCE_TENANT = "source-tenant"


# -- references ------------------------------------------------------------------------------------


def test_every_model_selector_shape_is_found():
    document = {
        "workflow": {
            "graph": {
                "nodes": [
                    {"data": {"type": "llm", "model": {"provider": COMPATIBLE, "name": "qwen", "mode": "chat"}}},
                    {
                        "data": {
                            "type": "agent",
                            "agent_parameters": {
                                "model": {"value": {"provider": OPENAI, "model": "gpt-4o", "model_type": "llm"}}
                            },
                        }
                    },
                    {
                        "data": {
                            "type": "knowledge-retrieval",
                            "multiple_retrieval_config": {
                                "reranking_model": {"provider": "xinference", "model": "bge"}
                            },
                        }
                    },
                ]
            }
        },
        "model_config": {
            "dataset_configs": {"reranking_model": {"reranking_provider_name": "cohere", "reranking_model_name": "r"}}
        },
        "agent_packages": {
            "a": {
                "soul": {"model": {"plugin_id": "langgenius/tongyi", "model_provider": "tongyi", "model": "qwen-max"}}
            }
        },
    }

    assert collect(document).models == {
        ModelRef(COMPATIBLE, "qwen", "llm"),
        ModelRef(OPENAI, "gpt-4o", "llm"),
        ModelRef("xinference", "bge", "rerank"),
        ModelRef("cohere", "r", "rerank"),
        ModelRef("langgenius/tongyi/tongyi", "qwen-max", "llm"),
    }


def test_the_closure_carries_the_credential_each_model_runs_with(sqlite_session: Session):
    tenant = make_tenant(sqlite_session)
    custom = make_custom_model_credential(sqlite_session, tenant, model="qwen2.5-72b")
    # Stored under the short name, as older rows are; the reference uses the full id.
    provider = make_provider_credential(sqlite_session, tenant, provider="openai")
    make_provider_credential(sqlite_session, tenant, name="没在用的", current=False)
    app_id = make_app(sqlite_session, tenant, name="问答流程")
    graph = {
        "nodes": [
            {
                "id": "a",
                "data": {"type": "llm", "model": {"provider": COMPATIBLE, "name": "qwen2.5-72b", "mode": "chat"}},
            },
            {"id": "b", "data": {"type": "llm", "model": {"provider": OPENAI, "name": "gpt-4o", "mode": "chat"}}},
            # Never configured here (a system-hosted provider, say): nothing to carry.
            {"id": "c", "data": {"type": "llm", "model": {"provider": "langgenius/x/x", "name": "m", "mode": "chat"}}},
        ]
    }
    make_workflow(sqlite_session, tenant, app_id, graph)
    sqlite_session.commit()

    resolution = SourceCatalog(sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT).resolve(
        [resource_key(ResourceType.APP, app_id)]
    )

    assert set(resolution.nodes) == {f"app:{app_id}", f"model_credential:{custom}", f"model_credential:{provider}"}
    assert resolution.nodes[f"model_credential:{custom}"].meta == {
        "provider": COMPATIBLE,
        "credential_name": "内网 vLLM",
        "scope": "model",
        "model": "qwen2.5-72b",
        "model_type": "llm",
    }
    assert resolution.nodes[f"model_credential:{provider}"].meta["scope"] == "provider"
    assert resolution.missing == {}


# -- export ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("include_secrets", [False, True])
def test_plain_fields_always_travel_and_secrets_only_when_asked(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch, include_secrets: bool
):
    tenant = make_tenant(sqlite_session)
    credential = make_custom_model_credential(
        sqlite_session,
        tenant,
        config={"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": "enc:k", "context_size": "32768"},
    )
    sqlite_session.commit()
    monkeypatch.setattr(
        exporter_module, "encrypter", SimpleNamespace(decrypt_token=lambda **kwargs: kwargs["token"][4:])
    )
    monkeypatch.setattr(Exporter, "_model_secret_variables", lambda *_args, **_kwargs: {"api_key"})
    exporter = Exporter(
        tenant_id=tenant, version=ExportVersion.DRAFT, include_secrets=include_secrets, log=lambda *_args: None
    )
    node = SourceCatalog(sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT).node(
        f"model_credential:{credential}"
    )
    assert node is not None
    resource = PackageResource(key=node.key, type=node.type, id=node.id, name=node.name, meta=dict(node.meta))

    document = json.loads(exporter._model_credential_document(sqlite_session, node, resource))

    plain = {"endpoint_url": "http://10.0.0.8:8000/v1", "context_size": "32768"}
    if include_secrets:
        assert document["credentials"] == {**plain, "api_key": "k"}
        assert (resource.meta["credentials_included"], resource.meta["missing_secrets"]) == (True, [])
    else:
        assert document["credentials"] == plain
        assert (resource.meta["credentials_included"], resource.meta["missing_secrets"]) == (False, ["api_key"])


def test_a_credential_without_a_key_travels_whole_even_without_secrets(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
):
    tenant = make_tenant(sqlite_session)
    credential = make_custom_model_credential(
        sqlite_session, tenant, config={"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": ""}
    )
    sqlite_session.commit()
    monkeypatch.setattr(Exporter, "_model_secret_variables", lambda *_args, **_kwargs: {"api_key"})
    exporter = Exporter(tenant_id=tenant, version=ExportVersion.DRAFT, include_secrets=False, log=lambda *_args: None)
    node = SourceCatalog(sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT).node(
        f"model_credential:{credential}"
    )
    assert node is not None
    resource = PackageResource(key=node.key, type=node.type, id=node.id, name=node.name, meta=dict(node.meta))

    document = json.loads(exporter._model_credential_document(sqlite_session, node, resource))

    assert document["credentials"] == {"endpoint_url": "http://10.0.0.8:8000/v1"}
    assert resource.meta["credentials_included"] is True


# -- import ----------------------------------------------------------------------------------------


def _model_resource(credential_id: str, *, missing: list[str]) -> tuple[PackageResource, bytes]:
    resource = PackageResource(
        key=f"model_credential:{credential_id}",
        type=ResourceType.MODEL_CREDENTIAL,
        id=credential_id,
        name="openai_api_compatible · qwen2.5-72b · 内网 vLLM",
        published=True,
        meta={
            "provider": COMPATIBLE,
            "credential_name": "内网 vLLM",
            "scope": "model",
            "model": "qwen2.5-72b",
            "model_type": "llm",
            "credentials_included": not missing,
            "missing_secrets": missing,
        },
    )
    values: dict[str, str] = {"endpoint_url": "http://10.0.0.8:8000/v1"}
    if not missing:
        values["api_key"] = "k"
    return resource, json.dumps({"credentials": values}).encode()


def _package(*, missing: list[str]) -> tuple[PackageReader, str, str]:
    credential_id, app_id = new_id(), new_id()
    manifest = Manifest(
        source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 11, 8)),
        options=PackageOptions(version=ExportVersion.DRAFT, include_secrets=not missing),
    )
    writer = PackageWriter(manifest)
    dsl = {
        "version": "0.6.0",
        "kind": "app",
        "app": {"name": "问答流程", "mode": "workflow"},
        "workflow": {
            "graph": {
                "nodes": [
                    {
                        "id": "llm",
                        "data": {
                            "type": "llm",
                            "model": {"provider": COMPATIBLE, "name": "qwen2.5-72b", "mode": "chat"},
                        },
                    }
                ]
            }
        },
    }
    writer.add_resource(
        PackageResource(
            key=f"app:{app_id}",
            type=ResourceType.APP,
            id=app_id,
            name="问答流程",
            selected=True,
            depends_on=[f"model_credential:{credential_id}"],
            meta={"mode": "workflow"},
        ),
        "app.yml",
        yaml.dump(dsl, allow_unicode=True).encode(),
    )
    resource, payload = _model_resource(credential_id, missing=missing)
    writer.add_resource(resource, "credential.json", payload)
    return PackageReader.open(writer.build()), app_id, credential_id


class RecordingDsl:
    tenant_id = ""

    def __init__(self, session: Session) -> None:
        self._session = session

    def import_app(self, *, yaml_content, name=None, app_id=None, import_app_id=None, **_upstream_kwargs):
        data = yaml.safe_load(yaml_content)
        target_id = app_id or import_app_id or new_id()
        if app_id is None:
            make_app(self._session, self.tenant_id, name=name or data["app"]["name"], app_id=target_id)
        return SimpleNamespace(id=new_id(), status=ImportStatus.COMPLETED, app_id=target_id, warnings=[], error="")

    @staticmethod
    def decrypt_dataset_id(value: str, *_args: object) -> str | None:
        return value


class FakeModelProviderService:
    """``ModelProviderService`` without validation calls or encryption: rows in, calls recorded."""

    calls: list[tuple[str, dict[str, object]]] = []
    session: Session | None = None
    installed: set[str] = {COMPATIBLE, OPENAI}

    def _check(self, provider: str) -> None:
        if provider not in self.installed:
            raise ProviderNotFoundError(f"Provider {provider} does not exist.")

    def create_model_credential(self, *, tenant_id, provider, model_type, model, credentials, credential_name):
        self._check(provider)
        FakeModelProviderService.calls.append(("create_model", {"credentials": credentials, "name": credential_name}))
        assert self.session is not None
        credential_id = make_custom_model_credential(
            self.session, tenant_id, provider=provider, model=model, model_type=model_type, name=credential_name
        )
        self.session.commit()
        return credential_id

    def create_provider_credential(self, *, tenant_id, provider, credentials, credential_name):
        self._check(provider)
        FakeModelProviderService.calls.append(("create_provider", {"credentials": credentials}))
        assert self.session is not None
        credential_id = make_provider_credential(
            self.session, tenant_id, provider=provider, name=credential_name or "API KEY 1"
        )
        self.session.commit()
        return credential_id

    def update_model_credential(self, *, credentials, credential_id, credential_name, **_scope):
        FakeModelProviderService.calls.append(
            ("update_model", {"credentials": credentials, "id": credential_id, "name": credential_name})
        )

    def update_provider_credential(self, *, credentials, credential_id, credential_name, **_scope):
        FakeModelProviderService.calls.append(
            ("update_provider", {"credentials": credentials, "id": credential_id, "name": credential_name})
        )


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> type[FakeModelProviderService]:
    FakeModelProviderService.calls = []
    FakeModelProviderService.session = sqlite_session
    monkeypatch.setattr(importer_module, "AppDslService", RecordingDsl)
    monkeypatch.setattr(importer_module, "ModelProviderService", FakeModelProviderService)
    return FakeModelProviderService


def _run(
    target: str,
    admin: str,
    reader: PackageReader,
    *,
    strategies: dict[str, str] | None = None,
    confirmed: dict[str, str] | None = None,
    settings: dict[str, dict[str, object]] | None = None,
) -> tuple[ImportOutcome, list[str]]:
    lines: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(
            strategies=strategies or {}, confirmed_overwrites=confirmed or {}, settings=settings or {}
        ),
        log=lambda level, message, _key: lines.append(f"{level.value}: {message}"),
    ).run()
    return outcome, lines


def test_a_fresh_environment_gets_the_model_credential_before_the_app(
    sqlite_session: Session, upstream: type[FakeModelProviderService]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, _app_id, _credential_id = _package(missing=[])

    outcome, lines = _run(target, admin, reader)

    assert [(item.type, item.action) for item in outcome.results] == [
        ("model_credential", CREATED),
        ("app", CREATED),
    ], lines
    assert upstream.calls == [
        (
            "create_model",
            {"credentials": {"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": "k"}, "name": "内网 vLLM"},
        )
    ]


def test_without_secrets_the_key_typed_into_the_plan_is_used(
    sqlite_session: Session, upstream: type[FakeModelProviderService]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, _app_id, credential_id = _package(missing=["api_key"])

    outcome, lines = _run(
        target, admin, reader, settings={f"model_credential:{credential_id}": {"credentials": {"api_key": "typed"}}}
    )

    assert {item.type: item.action for item in outcome.results} == {"model_credential": CREATED, "app": CREATED}, lines
    assert upstream.calls[0][1]["credentials"] == {"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": "typed"}


@pytest.mark.usefixtures("upstream")
def test_without_secrets_and_nothing_typed_in_it_fails_with_what_to_do(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, *_ = _package(missing=["api_key"])

    outcome, _lines = _run(target, admin, reader)

    failed = next(item for item in outcome.results if item.type == "model_credential")
    assert failed.action == "failed"
    assert "api_key" in failed.message
    assert "请在导入计划里填写" in failed.message
    assert next(item for item in outcome.results if item.type == "app").action == CREATED


def test_a_provider_without_its_plugin_says_to_install_it(
    sqlite_session: Session, upstream: type[FakeModelProviderService], monkeypatch: pytest.MonkeyPatch
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    monkeypatch.setattr(upstream, "installed", set())
    reader, *_ = _package(missing=[])

    outcome, _lines = _run(target, admin, reader)

    failed = next(item for item in outcome.results if item.type == "model_credential")
    assert failed.action == "failed"
    assert "请先在「插件」中上传安装" in failed.message


def test_overwriting_keeps_the_secrets_the_package_lacks(
    sqlite_session: Session, upstream: type[FakeModelProviderService]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    existing = make_custom_model_credential(sqlite_session, target)
    sqlite_session.commit()
    RecordingDsl.tenant_id = target
    reader, _app_id, credential_id = _package(missing=["api_key"])
    key = f"model_credential:{credential_id}"

    outcome, lines = _run(target, admin, reader, strategies={key: OVERWRITE}, confirmed={key: existing})

    assert next(item for item in outcome.results if item.type == "model_credential").action == OVERWRITTEN, lines
    assert upstream.calls == [
        (
            "update_model",
            {
                # Upstream reads the hidden marker as "keep what is stored".
                "credentials": {"endpoint_url": "http://10.0.0.8:8000/v1", "api_key": HIDDEN_VALUE},
                "id": existing,
                "name": "内网 vLLM",
            },
        )
    ]


# -- plan and matching -----------------------------------------------------------------------------


def test_the_plan_asks_for_the_missing_key(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    sqlite_session.commit()
    reader, _app_id, credential_id = _package(missing=["api_key"])

    plan = analyze(sqlite_session, tenant_id=target, manifest=reader.manifest)

    resource = next(item for item in plan["resources"] if item["key"] == f"model_credential:{credential_id}")
    assert resource["inputs"] == {"credentials": ["api_key"]}
    assert resource["suggested"] == CREATE
    assert any("请在下方填写" in note for note in resource["notes"])


def test_a_model_configured_here_already_is_reused(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    here = make_custom_model_credential(sqlite_session, target, name="本环境的")
    sqlite_session.commit()
    resource, _payload = _model_resource(new_id(), missing=["api_key"])

    match = Matcher(sqlite_session, tenant_id=target, source_tenant_id=SOURCE_TENANT).match(resource)

    assert match is not None
    assert (match.by, match.target_id) == ("provider", here)
    assert allowed_strategies(resource, match) == [SKIP, COPY]
    assert suggested_strategy(resource, match) == SKIP


def test_the_same_named_provider_credential_is_the_same_credential(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    here = make_provider_credential(sqlite_session, target, provider="openai", name="生产 Key")
    sqlite_session.commit()
    resource = PackageResource(
        key="model_credential:x",
        type=ResourceType.MODEL_CREDENTIAL,
        id=new_id(),
        name="openai · 生产 Key",
        meta={"provider": OPENAI, "credential_name": "生产 Key", "scope": "provider"},
    )

    match = Matcher(sqlite_session, tenant_id=target, source_tenant_id=SOURCE_TENANT).match(resource)

    assert match is not None
    assert (match.by, match.target_id) == ("name", here)
    assert allowed_strategies(resource, match) == [SKIP, OVERWRITE]


def test_typed_in_credentials_are_kept_to_the_asked_fields_and_encrypted(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        service_module,
        "encrypter",
        SimpleNamespace(
            encrypt_token=lambda _tenant, value: f"enc:{value}", decrypt_token=lambda _tenant, value: value[4:]
        ),
    )
    planned = {"model_credential:1": {"name": "qwen", "inputs": {"credentials": ["api_key"]}}}

    sealed = _seal_settings(
        "tenant", planned, {"model_credential:1": {"credentials": {"api_key": "k", "endpoint_url": "nope"}}}
    )

    assert sealed == {"model_credential:1": {"credentials": {"api_key": "enc:k"}}}
    assert _open_settings("tenant", sealed) == {"model_credential:1": {"credentials": {"api_key": "k"}}}
