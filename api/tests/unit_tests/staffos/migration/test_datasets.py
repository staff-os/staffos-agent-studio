"""Knowledge bases, when the export includes them: rebuilt in the target from their original files.

Matched by name they work only where a knowledge base of that name already exists -- never in a
brand-new environment. Included, each one an app or agent uses travels with its settings and the
original file of every uploaded document; the import creates it, uploads the files again and lets
the target index them with its own models. Upstream's dataset and document services (which take a
Redis lock and queue indexing on Celery) are faked here.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml
from sqlalchemy.orm import Session

from models.dataset import Dataset
from services.entities.dsl_entities import ImportStatus
from staffos.migration import exporter as exporter_module
from staffos.migration import importer as importer_module
from staffos.migration.catalog import SourceCatalog
from staffos.migration.exporter import Exporter
from staffos.migration.importer import COPIED, CREATED, Importer, ImportOptions
from staffos.migration.matching import COPY, SKIP, Matcher, allowed_strategies, suggested_strategy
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
from tests.unit_tests.staffos.migration.support import (
    FakeStorage,
    insert,
    make_account,
    make_app,
    make_custom_model_credential,
    make_dataset,
    make_document,
    make_tenant,
    make_workflow,
    new_id,
)

SOURCE_TENANT = "source-tenant"
EMBEDDING = "langgenius/openai_api_compatible/openai_api_compatible"


def _high_quality(session: Session, dataset_id: str) -> None:
    session.execute(
        sa.update(Dataset)
        .where(Dataset.id == dataset_id)
        .values(
            indexing_technique="high_quality",
            embedding_model_provider=EMBEDDING,
            embedding_model="bge-m3",
            retrieval_model={"search_method": "semantic_search", "reranking_enable": False, "top_k": 4},
        )
    )


def _retrieval_app(session: Session, tenant: str, dataset_id: str) -> str:
    app_id = make_app(session, tenant, name="制度问答")
    graph = {"nodes": [{"id": "kr", "data": {"type": "knowledge-retrieval", "dataset_ids": [dataset_id]}}]}
    make_workflow(session, tenant, app_id, graph)
    return app_id


# -- closure ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("include_datasets", [True, False])
def test_included_knowledge_bases_travel_with_their_embedding_model(sqlite_session: Session, include_datasets: bool):
    tenant = make_tenant(sqlite_session)
    dataset = make_dataset(sqlite_session, tenant, name="员工制度")
    _high_quality(sqlite_session, dataset)
    embedding = make_custom_model_credential(sqlite_session, tenant, model="bge-m3", model_type="text-embedding")
    make_document(sqlite_session, tenant, dataset, name="考勤制度", content=b"# x")
    make_document(sqlite_session, tenant, dataset, name="Notion 页面")
    app_id = _retrieval_app(sqlite_session, tenant, dataset)
    sqlite_session.commit()

    resolution = SourceCatalog(
        sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT, include_datasets=include_datasets
    ).resolve([resource_key(ResourceType.APP, app_id)])

    if include_datasets:
        assert set(resolution.nodes) == {f"app:{app_id}", f"dataset:{dataset}", f"model_credential:{embedding}"}
        node = resolution.nodes[f"dataset:{dataset}"]
        assert (node.meta["document_count"], node.meta["skipped_documents"]) == (1, 1)
        # Travels itself, so it is no longer a name reference.
        assert resolution.datasets == {}
    else:
        assert set(resolution.nodes) == {f"app:{app_id}"}
        assert set(resolution.datasets) == {dataset}


def test_an_external_knowledge_base_stays_a_reference(sqlite_session: Session):
    tenant = make_tenant(sqlite_session)
    dataset = make_dataset(sqlite_session, tenant, name="外部知识库")
    sqlite_session.execute(sa.update(Dataset).where(Dataset.id == dataset).values(provider="external"))
    app_id = _retrieval_app(sqlite_session, tenant, dataset)
    sqlite_session.commit()

    resolution = SourceCatalog(
        sqlite_session, tenant_id=tenant, version=ExportVersion.DRAFT, include_datasets=True
    ).resolve([resource_key(ResourceType.APP, app_id)])

    assert set(resolution.nodes) == {f"app:{app_id}"}
    assert set(resolution.datasets) == {dataset}


# -- export ----------------------------------------------------------------------------------------


def test_the_original_files_and_split_rules_are_exported(sqlite_session: Session, monkeypatch: pytest.MonkeyPatch):
    tenant = make_tenant(sqlite_session)
    storage = FakeStorage()
    dataset = make_dataset(sqlite_session, tenant, name="员工制度")
    _high_quality(sqlite_session, dataset)
    make_document(
        sqlite_session,
        tenant,
        dataset,
        name="考勤制度",
        content="# 考勤\n九点上班".encode(),
        storage=storage,
        rules={"segmentation": {"separator": "###", "max_tokens": 800}},
    )
    make_document(sqlite_session, tenant, dataset, name="Notion 页面")
    sqlite_session.commit()
    monkeypatch.setattr(exporter_module, "storage", storage)
    logs: list[str] = []
    exporter = Exporter(
        tenant_id=tenant,
        version=ExportVersion.DRAFT,
        include_secrets=False,
        include_datasets=True,
        log=lambda _level, message, _key: logs.append(message),
    )
    node = SourceCatalog(sqlite_session, tenant_id=tenant, include_datasets=True).node(f"dataset:{dataset}")
    assert node is not None
    writer = PackageWriter(
        Manifest(source=PackageSource(tenant_id=tenant, exported_at=datetime(2026, 11, 8)), options=PackageOptions())
    )
    resource = PackageResource(key=node.key, type=node.type, id=node.id, name=node.name, meta=dict(node.meta))

    document = json.loads(exporter._dataset_document(sqlite_session, writer, node, resource))

    assert (document["name"], document["indexing_technique"], document["embedding_model"]) == (
        "员工制度",
        "high_quality",
        "bge-m3",
    )
    [entry] = document["documents"]
    assert entry["name"] == "考勤制度"
    assert entry["process_rule"] == {
        "mode": "custom",
        "rules": {"segmentation": {"separator": "###", "max_tokens": 800}},
    }
    [packaged] = writer.manifest.files
    assert (packaged.sha256, packaged.name) == (entry["file"]["sha256"], "考勤制度.md")
    assert any("1 个文档没有可迁移的原文件" in line for line in logs)


# -- import ----------------------------------------------------------------------------------------


def _package() -> tuple[PackageReader, str, str]:
    dataset_id, app_id = new_id(), new_id()
    manifest = Manifest(
        source=PackageSource(tenant_id=SOURCE_TENANT, exported_at=datetime(2026, 11, 8)),
        options=PackageOptions(version=ExportVersion.DRAFT, include_datasets=True),
    )
    writer = PackageWriter(manifest)
    digest = writer.add_file(name="考勤制度.md", payload="# 考勤".encode(), mime_type="text/markdown")
    writer.add_resource(
        PackageResource(
            key=f"dataset:{dataset_id}",
            type=ResourceType.DATASET,
            id=dataset_id,
            name="员工制度",
            meta={"name": "员工制度", "indexing_technique": "high_quality", "document_count": 1},
        ),
        "dataset.json",
        json.dumps(
            {
                "name": "员工制度",
                "description": "",
                "permission": "all_team_members",
                "indexing_technique": "high_quality",
                "embedding_model_provider": EMBEDDING,
                "embedding_model": "bge-m3",
                "retrieval_model": {
                    "search_method": "semantic_search",
                    "reranking_enable": False,
                    "top_k": 4,
                    "score_threshold_enabled": False,
                },
                "documents": [
                    {
                        "name": "考勤制度",
                        "file": {"sha256": digest, "name": "考勤制度.md", "mime_type": "text/markdown"},
                        "doc_form": "text_model",
                        "doc_language": "Chinese Simplified",
                        "process_rule": {
                            "mode": "custom",
                            "rules": {
                                "pre_processing_rules": [],
                                "segmentation": {"separator": "###", "max_tokens": 800},
                            },
                        },
                    }
                ],
            }
        ).encode(),
    )
    dsl = {
        "version": "0.6.0",
        "kind": "app",
        "app": {"name": "制度问答", "mode": "workflow"},
        "workflow": {
            "graph": {"nodes": [{"id": "kr", "data": {"type": "knowledge-retrieval", "dataset_ids": [dataset_id]}}]}
        },
    }
    writer.add_resource(
        PackageResource(
            key=f"app:{app_id}",
            type=ResourceType.APP,
            id=app_id,
            name="制度问答",
            selected=True,
            depends_on=[f"dataset:{dataset_id}"],
            meta={"mode": "workflow"},
        ),
        "app.yml",
        yaml.dump(dsl, allow_unicode=True).encode(),
    )
    return PackageReader.open(writer.build()), dataset_id, app_id


class Upstream:
    """Dataset, document and file services that write rows and record what they were asked."""

    datasets: list[dict[str, object]] = []
    documents: list[object] = []
    imported: list[dict[str, object]] = []
    tenant_id = ""


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> type[Upstream]:
    Upstream.datasets, Upstream.documents, Upstream.imported = [], [], []

    def create_empty_dataset(*, tenant_id, name, indexing_technique, session, **settings):
        dataset_id = new_id()
        Upstream.datasets.append({"name": name, "indexing_technique": indexing_technique, **settings})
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
            created_at=datetime(2026, 11, 8),
            updated_at=datetime(2026, 11, 8),
        )
        return SimpleNamespace(id=dataset_id)

    def save_document_with_dataset_id(dataset, knowledge_config, _account, **_rest):
        Upstream.documents.append((dataset.id, knowledge_config))
        return [], "batch"

    class Files:
        def __init__(self, *_args: object) -> None:
            pass

        def upload_file(self, *, filename, content, **_rest):
            return SimpleNamespace(id=f"upload-of-{filename}-{len(content)}")

    class Dsl:
        def __init__(self, session: Session) -> None:
            self._session = session

        def import_app(self, *, yaml_content, name=None, app_id=None, import_app_id=None, **_rest):
            data = yaml.safe_load(yaml_content)
            target_id = app_id or import_app_id or new_id()
            make_app(self._session, Upstream.tenant_id, name=name or data["app"]["name"], app_id=target_id)
            Upstream.imported.append(data)
            return SimpleNamespace(id=new_id(), status=ImportStatus.COMPLETED, app_id=target_id, warnings=[], error="")

        @staticmethod
        def decrypt_dataset_id(value: str, *_args: object) -> str | None:
            return value

    def create_dataset(context, *, values):
        with importer_module.session_factory.create_session() as session:
            dataset = create_empty_dataset(tenant_id=context.active_workspace_id, session=session, **values)
            session.commit()
            return {"id": dataset.id}

    def create_documents(_context, *, dataset_id, settings):
        return save_document_with_dataset_id(SimpleNamespace(id=dataset_id), importer_module.KnowledgeConfig.model_validate(settings), None)

    knowledge = SimpleNamespace(
        datasets=SimpleNamespace(create_dataset_with_requested_permission=create_dataset),
        documents=SimpleNamespace(create_documents=create_documents),
    )
    monkeypatch.setattr(importer_module, "application_services", lambda: SimpleNamespace(knowledge=knowledge))
    monkeypatch.setattr(importer_module, "FileService", Files)
    monkeypatch.setattr(importer_module, "AppDslService", Dsl)
    return Upstream


def _run(target: str, admin: str, reader: PackageReader, strategies: dict[str, str] | None = None):
    lines: list[str] = []
    outcome = Importer(
        tenant_id=target,
        account_id=admin,
        task_id=new_id(),
        reader=reader,
        options=ImportOptions(strategies=strategies or {}),
        log=lambda level, message, _key: lines.append(f"{level.value}: {message}"),
    ).run()
    return outcome, lines


def test_a_fresh_environment_gets_the_knowledge_base_and_the_app_searches_it(
    sqlite_session: Session, upstream: type[Upstream]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    sqlite_session.commit()
    upstream.tenant_id = target
    reader, _dataset_id, _app_id = _package()

    outcome, lines = _run(target, admin, reader)

    assert [(item.type, item.action) for item in outcome.results] == [("dataset", CREATED), ("app", CREATED)], lines
    created = next(item for item in outcome.results if item.type == "dataset")
    assert upstream.datasets[0]["name"] == "员工制度"
    assert upstream.datasets[0]["embedding_model"] == "bge-m3"
    [(dataset_id, config)] = upstream.documents
    assert dataset_id == created.target_id
    assert config.data_source.info_list.file_info_list.file_ids == ["upload-of-考勤制度.md-8"]
    assert config.process_rule.rules.segmentation.separator == "###"
    assert config.indexing_technique == "high_quality"
    nodes = upstream.imported[0]["workflow"]["graph"]["nodes"]
    assert nodes[0]["data"]["dataset_ids"] == [created.target_id]
    assert any("正在后台切片、建立索引" in line for line in lines)


def test_a_knowledge_base_here_by_that_name_is_reused_and_a_copy_is_renamed(
    sqlite_session: Session, upstream: type[Upstream]
):
    target = make_tenant(sqlite_session)
    admin = make_account(sqlite_session, target)
    here = make_dataset(sqlite_session, target, name="员工制度")
    sqlite_session.commit()
    upstream.tenant_id = target
    reader, dataset_id, _app_id = _package()
    resource = next(item for item in reader.manifest.resources if item.type == ResourceType.DATASET)

    match = Matcher(sqlite_session, tenant_id=target, source_tenant_id=SOURCE_TENANT).match(resource)
    assert match is not None
    assert (match.by, match.target_id) == ("name", here)
    assert allowed_strategies(resource, match) == [SKIP, COPY]
    assert suggested_strategy(resource, match) == SKIP

    outcome, lines = _run(target, admin, reader)
    assert [(item.type, item.action) for item in outcome.results] == [("dataset", "skipped"), ("app", CREATED)], lines
    assert upstream.imported[0]["workflow"]["graph"]["nodes"][0]["data"]["dataset_ids"] == [here]

    reader, dataset_id, _app_id = _package()
    outcome, lines = _run(target, admin, reader, strategies={f"dataset:{dataset_id}": COPY})
    assert next(item for item in outcome.results if item.type == "dataset").action == COPIED, lines
    assert upstream.datasets[-1]["name"] == "员工制度（副本）"


def test_the_plan_says_documents_will_be_reindexed(sqlite_session: Session):
    target = make_tenant(sqlite_session)
    sqlite_session.commit()
    reader, dataset_id, _app_id = _package()

    plan = analyze(sqlite_session, tenant_id=target, manifest=reader.manifest)

    resource = next(item for item in plan["resources"] if item["key"] == f"dataset:{dataset_id}")
    assert any("上传 1 个文档" in note for note in resource["notes"])
    assert any("嵌入模型" in note for note in resource["notes"])
