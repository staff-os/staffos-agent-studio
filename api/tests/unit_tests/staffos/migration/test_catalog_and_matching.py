"""What an export pulls in, and what an import recognises."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.agent_config_entities import AgentSoulConfig
from models.model import App
from models.workflow import Workflow
from staffos.migration.catalog import SourceCatalog
from staffos.migration.matching import COPY, CREATE, OVERWRITE, SKIP, Matcher, allowed_strategies, suggested_strategy
from staffos.migration.models import MigrationResourceMap
from staffos.migration.package import ExportVersion, PackageResource, ResourceType, resource_key
from staffos.migration.planner import analyze
from tests.unit_tests.staffos.migration.support import (
    BASE_TIME,
    bind_skill,
    insert,
    make_agent,
    make_api_tool,
    make_app,
    make_dataset,
    make_skill,
    make_tenant,
    make_workflow,
    make_workflow_tool,
    new_id,
)


def _source(session: Session) -> dict[str, str]:
    """A workspace where an app and an agent both lean on other resources."""
    tenant = make_tenant(session, "研发环境")
    tool_app = make_app(session, tenant, name="查询子流程")
    make_workflow(session, tenant, tool_app, {"nodes": []})
    make_workflow(session, tenant, tool_app, {"nodes": []}, version="1")
    workflow_tool = make_workflow_tool(session, tenant, tool_app)
    api_tool = make_api_tool(session, tenant)
    dataset = make_dataset(session, tenant, name="制度库")
    app = make_app(session, tenant, name="报销流程")
    make_workflow(
        session,
        tenant,
        app,
        {
            "nodes": [
                {"id": "1", "data": {"type": "tool", "provider_type": "workflow", "provider_id": workflow_tool}},
                {"id": "2", "data": {"type": "tool", "provider_type": "api", "provider_id": api_tool}},
                {"id": "3", "data": {"type": "knowledge-retrieval", "dataset_ids": [dataset]}},
            ]
        },
    )
    skill = make_skill(session, tenant)
    agent_app = make_app(session, tenant, name="报销助手", mode="agent")
    soul = AgentSoulConfig.model_validate(
        {
            "tools": {
                "dify_tools": [
                    {"provider_type": "workflow", "provider_id": workflow_tool, "tool_name": "lookup"},
                ]
            }
        }
    )
    agent = make_agent(session, tenant, name="报销助手", app_id=agent_app, soul=soul)
    bind_skill(session, tenant, agent, skill)
    session.commit()
    return {
        "tenant": tenant,
        "app": app,
        "tool_app": tool_app,
        "workflow_tool": workflow_tool,
        "api_tool": api_tool,
        "dataset": dataset,
        "skill": skill,
        "agent": agent,
        "agent_app": agent_app,
    }


class TestCatalog:
    @pytest.mark.parametrize("version", [ExportVersion.DRAFT, ExportVersion.PUBLISHED])
    def test_tool_dependencies_export_the_bound_version_and_its_dependencies(self, sqlite_session, version):
        ids = _source(sqlite_session)
        pinned = sqlite_session.scalar(
            select(Workflow).where(
                Workflow.app_id == ids["tool_app"],
                Workflow.version == "1",
            )
        )
        assert pinned is not None
        import json

        pinned.graph = json.dumps(
            {
                "nodes": [
                    {
                        "data": {
                            "type": "tool",
                            "provider_type": "api",
                            "provider_id": ids["api_tool"],
                        }
                    }
                ]
            }
        )
        latest = make_workflow(sqlite_session, ids["tenant"], ids["tool_app"], {"nodes": []}, version="3")
        app = sqlite_session.get(App, ids["tool_app"])
        app.workflow_id = latest
        sqlite_session.commit()
        catalog = SourceCatalog(sqlite_session, tenant_id=ids["tenant"], version=version)
        catalog.list_tree()

        resolution = catalog.resolve([f"workflow_tool:{ids['workflow_tool']}"])

        dependency = resolution.nodes[f"app:{ids['tool_app']}"]
        assert dependency.meta["workflow_id"] == pinned.id
        assert dependency.meta["workflow_tool_version"] == "1"
        assert f"api_tool:{ids['api_tool']}" in dependency.depends_on

    def test_selected_draft_and_tool_snapshot_have_distinct_stable_identities(self, sqlite_session):
        ids = _source(sqlite_session)
        catalog = SourceCatalog(sqlite_session, tenant_id=ids["tenant"], version=ExportVersion.DRAFT)
        selected = [f"app:{ids['tool_app']}", f"workflow_tool:{ids['workflow_tool']}"]
        first = catalog.resolve(selected)
        tool = first.nodes[selected[1]]
        snapshot = first.nodes[tool.depends_on[0]]
        assert snapshot.id != ids["tool_app"]
        assert snapshot.meta["source_app_id"] == ids["tool_app"]
        assert snapshot.meta["workflow_tool_version"] == "1"
        assert not first.nodes[selected[0]].meta["exports_published"]
        second = catalog.resolve(list(reversed(selected)))
        assert second.nodes[selected[1]].depends_on == tool.depends_on

    def test_missing_bound_version_does_not_fall_back_to_draft(self, sqlite_session):
        ids = _source(sqlite_session)
        pinned = sqlite_session.scalar(
            select(Workflow).where(
                Workflow.app_id == ids["tool_app"],
                Workflow.version == "1",
            )
        )
        sqlite_session.delete(pinned)
        sqlite_session.commit()
        key = f"workflow_tool:{ids['workflow_tool']}"
        resolution = SourceCatalog(sqlite_session, tenant_id=ids["tenant"]).resolve([key])
        assert key in resolution.missing
        assert f"app:{ids['tool_app']}" not in resolution.nodes

    def test_the_tree_lists_agents_apart_from_apps(self, sqlite_session: Session):
        ids = _source(sqlite_session)

        tree = SourceCatalog(sqlite_session, tenant_id=ids["tenant"]).list_tree()

        assert {item["id"] for item in tree["apps"]} == {ids["app"], ids["tool_app"]}
        assert [item["id"] for item in tree["agents"]] == [ids["agent"]]
        assert [item["id"] for item in tree["skills"]] == [ids["skill"]]

    def test_the_closure_follows_tools_into_their_apps_and_agents_into_their_skills(self, sqlite_session: Session):
        ids = _source(sqlite_session)
        catalog = SourceCatalog(sqlite_session, tenant_id=ids["tenant"], version=ExportVersion.PUBLISHED)

        resolution = catalog.resolve([resource_key(ResourceType.APP, ids["app"]), f"agent:{ids['agent']}"])

        assert set(resolution.nodes) == {
            f"app:{ids['app']}",
            f"agent:{ids['agent']}",
            f"workflow_tool:{ids['workflow_tool']}",
            f"app:{ids['tool_app']}",
            f"api_tool:{ids['api_tool']}",
            f"skill:{ids['skill']}",
        }
        # Knowledge bases are referenced, named, and not exported.
        assert resolution.datasets[ids["dataset"]]["name"] == "制度库"
        reverse = resolution.required_by()
        assert sorted(reverse[f"workflow_tool:{ids['workflow_tool']}"]) == sorted(
            [f"app:{ids['app']}", f"agent:{ids['agent']}"]
        )

    def test_an_unpublished_app_falls_back_to_its_draft(self, sqlite_session: Session):
        ids = _source(sqlite_session)

        node = SourceCatalog(sqlite_session, tenant_id=ids["tenant"]).node(f"app:{ids['app']}")

        assert node is not None
        assert node.published is False
        assert node.meta["exports_published"] is False

    def test_a_dangling_reference_is_reported_not_raised(self, sqlite_session: Session):
        tenant = make_tenant(sqlite_session)
        app = make_app(sqlite_session, tenant)
        make_workflow(
            sqlite_session,
            tenant,
            app,
            {"nodes": [{"id": "1", "data": {"type": "tool", "provider_type": "workflow", "provider_id": "gone"}}]},
        )
        sqlite_session.commit()

        resolution = SourceCatalog(sqlite_session, tenant_id=tenant).resolve([f"app:{app}"])

        assert resolution.missing == {"workflow_tool:gone": [f"app:{app}"]}


def _packaged(resource_type: ResourceType, resource_id: str, label: str, **meta) -> PackageResource:
    return PackageResource(
        key=resource_key(resource_type, resource_id),
        type=resource_type,
        id=resource_id,
        name=label,
        selected=True,
        meta=meta,
    )


class TestMatching:
    def test_lineage_wins_over_a_name_match(self, sqlite_session: Session):
        target = make_tenant(sqlite_session)
        renamed = make_app(sqlite_session, target, name="改过名的应用")
        make_app(sqlite_session, target, name="报销流程")
        insert(
            sqlite_session,
            MigrationResourceMap,
            id=new_id(),
            tenant_id=target,
            resource_type="app",
            source_tenant_id="source",
            source_id="src-app",
            target_id=renamed,
            created_at=BASE_TIME,
            updated_at=BASE_TIME,
        )
        sqlite_session.commit()

        match = Matcher(sqlite_session, tenant_id=target, source_tenant_id="source").match(
            _packaged(ResourceType.APP, "src-app", "报销流程", mode="workflow")
        )

        assert match is not None
        assert (match.by, match.target_id) == ("lineage", renamed)

    def test_a_kept_id_is_recognised(self, sqlite_session: Session):
        target = make_tenant(sqlite_session)
        app_id = make_app(sqlite_session, target, name="另一个名字")
        sqlite_session.commit()

        match = Matcher(sqlite_session, tenant_id=target, source_tenant_id="source").match(
            _packaged(ResourceType.APP, app_id, "报销流程", mode="workflow")
        )

        assert match is not None
        assert match.by == "id"

    def test_an_app_of_another_mode_cannot_be_overwritten(self, sqlite_session: Session):
        target = make_tenant(sqlite_session)
        make_app(sqlite_session, target, name="报销流程", mode="chat")
        sqlite_session.commit()
        resource = _packaged(ResourceType.APP, "src", "报销流程", mode="workflow")

        match = Matcher(sqlite_session, tenant_id=target, source_tenant_id="source").match(resource)

        assert match is not None
        assert match.by == "name"
        assert match.incompatible
        assert OVERWRITE not in allowed_strategies(resource, match)
        assert suggested_strategy(resource, match) == COPY

    def test_agents_are_found_through_their_kept_app_id(self, sqlite_session: Session):
        target = make_tenant(sqlite_session)
        app_id = make_app(sqlite_session, target, name="助手", mode="agent")
        agent_id = make_agent(sqlite_session, target, name="助手（目标）", app_id=app_id)
        sqlite_session.commit()

        match = Matcher(sqlite_session, tenant_id=target, source_tenant_id="source").match(
            _packaged(ResourceType.AGENT, "source-agent-id", "助手", app_id=app_id)
        )

        assert match is not None
        assert (match.by, match.target_id) == ("id", agent_id)

    def test_suggestions(self, sqlite_session: Session):
        target = make_tenant(sqlite_session)
        make_skill(sqlite_session, target)
        sqlite_session.commit()
        matcher = Matcher(sqlite_session, tenant_id=target, source_tenant_id="source")

        selected_skill = _packaged(ResourceType.SKILL, "s1", "报销助手", name="expense-helper")
        dependency_skill = selected_skill.model_copy(update={"selected": False})
        brand_new = _packaged(ResourceType.SKILL, "s2", "新技能", name="brand-new")

        same_name = matcher.match(selected_skill)
        assert same_name is not None
        assert same_name.by == "name"
        # Skill names are unique in a workspace, so a selected one with a taken name is the same skill...
        assert suggested_strategy(selected_skill, same_name) == OVERWRITE
        # ...and one that only came along as a dependency reuses what is already here.
        assert suggested_strategy(dependency_skill, same_name) == SKIP
        assert matcher.match(brand_new) is None
        assert suggested_strategy(brand_new, None) == CREATE

    def test_api_tools_are_never_copied(self):
        resource = _packaged(ResourceType.API_TOOL, "p", "weather", provider_name="weather")
        from staffos.migration.matching import Match

        match = Match(by="name", target_id="t", target_name="weather")
        assert allowed_strategies(resource, match) == [SKIP, OVERWRITE]
        assert suggested_strategy(resource, match) == SKIP


class TestAnalysis:
    def test_knowledge_bases_are_matched_by_name(self, sqlite_session: Session):
        from staffos.migration.package import ExternalRef, Manifest, PackageSource

        target = make_tenant(sqlite_session)
        target_dataset = make_dataset(sqlite_session, target, name="制度库")
        sqlite_session.commit()
        manifest = Manifest(
            source=PackageSource(tenant_id="source", exported_at=datetime(2026, 10, 22), app_version="1.17.1"),
            resources=[_packaged(ResourceType.SKILL, "s1", "报销助手", name="expense-helper")],
        )
        manifest.external_refs.datasets = [
            ExternalRef(id="source-ds", name="制度库", referenced_by=["app:x"]),
            ExternalRef(id="other-ds", name="不存在的库"),
        ]

        plan = analyze(sqlite_session, tenant_id=target, manifest=manifest)

        datasets = {item["id"]: item for item in plan["datasets"]}
        assert datasets["source-ds"]["target_id"] == target_dataset
        assert datasets["source-ds"]["by"] == "name"
        assert datasets["other-ds"]["target_id"] is None
        assert plan["resources"][0]["status"] == "new"
        assert plan["resources"][0]["allowed"] == [CREATE, SKIP]
