"""在测试部署中创建隔离工作空间，验收真实 Celery 迁移与 Service API 调用。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "api"))


def main(result_path: Path) -> None:
    import requests
    from app_factory import create_app
    from core.db.session_factory import session_factory
    from staffos.migration.package import ExportVersion, PackageReader
    from staffos.migration.service import MigrationService
    from models.account import Account, Tenant, TenantAccountJoin, TenantAccountRole
    from models.enums import ApiTokenType
    from models.model import ApiToken, App, AppMode
    from models.skill import SkillDraftFile
    from models.tools import WorkflowToolProvider
    from models.workflow import Workflow
    from services.skill_management_service import (
        SkillCreatePayload,
        SkillManagementService,
    )
    from services.workflow_service import WorkflowService
    from sqlalchemy import delete, select

    _, flask_app = create_app()
    evidence: dict = {"checks": [], "tasks": [], "workspaces": {}, "passed": False}
    tokens: list[str] = []
    stamp = uuid4().hex[:10]

    def check(label: str, condition: bool, **details) -> None:
        assert condition, (label, details)
        evidence["checks"].append({"name": label, **details})
        print(f"PASS {label}", flush=True)

    def node(node_id, kind, **data):
        return {
            "id": node_id,
            "type": "custom",
            "data": {"type": kind, "title": node_id, **data},
            "position": {"x": 100, "y": 100},
        }

    def graph(nodes, links):
        return {
            "nodes": nodes,
            "edges": [
                {
                    "id": f"{a}-{handle}-{b}",
                    "source": a,
                    "target": b,
                    "sourceHandle": handle,
                    "targetHandle": "target",
                    "type": "custom",
                }
                for a, b, handle in links
            ],
        }

    def value_graph(value):
        return graph(
            [
                node("start", "start", variables=[]),
                node("value", "template-transform", template=value, variables=[]),
                node(
                    "end",
                    "end",
                    outputs=[
                        {"variable": "result", "value_selector": ["value", "output"]}
                    ],
                ),
            ],
            [("start", "value", "source"), ("value", "end", "source")],
        )

    def tool_node(provider, name, step=None):
        parameters = {} if step is None else {"step": {"type": "mixed", "value": step}}
        return node(
            "call",
            "tool",
            provider_type="workflow",
            provider_id=provider,
            provider_name=name,
            tool_name=name,
            tool_label=name,
            tool_configurations={},
            tool_parameters=parameters,
        )

    def caller_graph(provider, name, step=None):
        return graph(
            [
                node("start", "start", variables=[]),
                tool_node(provider, name, step),
                node("answer", "answer", answer="{{#call.text#}}"),
            ],
            [("start", "call", "source"), ("call", "answer", "source")],
        )

    def cycle_graph(provider, name, value):
        return graph(
            [
                node(
                    "start",
                    "start",
                    variables=[
                        {
                            "variable": "step",
                            "label": "step",
                            "type": "text-input",
                            "required": True,
                            "max_length": 48,
                        }
                    ],
                ),
                node(
                    "branch",
                    "if-else",
                    cases=[
                        {
                            "case_id": "true",
                            "logical_operator": "and",
                            "conditions": [
                                {
                                    "id": "step-condition",
                                    "variable_selector": ["start", "step"],
                                    "comparison_operator": "is",
                                    "value": "go",
                                    "varType": "string",
                                }
                            ],
                        }
                    ],
                ),
                tool_node(provider, name, "stop"),
                node("value", "template-transform", template=value, variables=[]),
                node(
                    "end-call",
                    "end",
                    outputs=[
                        {"variable": "result", "value_selector": ["call", "text"]}
                    ],
                ),
                node(
                    "end-value",
                    "end",
                    outputs=[
                        {"variable": "result", "value_selector": ["value", "output"]}
                    ],
                ),
            ],
            [
                ("start", "branch", "source"),
                ("branch", "call", "true"),
                ("branch", "value", "false"),
                ("call", "end-call", "source"),
                ("value", "end-value", "source"),
            ],
        )

    def make_app(tenant, name, versions, *, mode=AppMode.WORKFLOW):
        with session_factory.create_session() as session:
            app = App()
            app.id, app.tenant_id, app.name, app.mode = str(uuid4()), tenant, name, mode
            app.enable_site, app.enable_api = True, True
            session.add(app)
            workflows = {}
            for version, body in versions:
                workflow = Workflow.new(
                    tenant_id=tenant,
                    app_id=app.id,
                    type="chat" if mode == AppMode.ADVANCED_CHAT else "workflow",
                    version=version,
                    graph=json.dumps(body),
                    features="{}",
                    created_by=actor,
                    environment_variables=[],
                    conversation_variables=[],
                    rag_pipeline_variables=[],
                )
                session.add(workflow)
                workflows[version] = workflow.id
                if version != "draft":
                    app.workflow_id = workflow.id
            session.commit()
            return app.id, workflows

    def make_tool(
        tenant, app_id, name, version="v1", provider_id=None, *, parameter=False
    ):
        with session_factory.create_session() as session:
            tool = WorkflowToolProvider(
                tenant_id=tenant,
                user_id=actor,
                app_id=app_id,
                version=version,
                name=name,
                label=name,
                icon=json.dumps({"content": "🔧", "background": "#ffffff"}),
                description="Migration acceptance fixture",
                parameter_configuration=json.dumps(
                    [{"name": "step", "description": "step", "form": "llm"}]
                    if parameter
                    else []
                ),
            )
            tool.id = provider_id or str(uuid4())
            session.add(tool)
            session.commit()
            return tool.id

    def account_for(tenant):
        with session_factory.create_session() as session:
            account = session.get(Account, actor)
            account.set_tenant_id_with_session(tenant, session=session)
            return account

    def wait(tenant, task_id):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            state = MigrationService.get_task(tenant_id=tenant, task_id=task_id)
            if state["status"] in {"succeeded", "partial", "failed"}:
                evidence["tasks"].append(
                    {
                        "id": task_id,
                        "kind": state["kind"],
                        "status": state["status"],
                        "summary": state.get("summary"),
                        "error": state.get("error"),
                    }
                )
                assert state["status"] == "succeeded", state
                return state
            time.sleep(1)
        raise TimeoutError(f"Migration task {task_id} is still running")

    def export(keys, version):
        task = MigrationService.create_export(
            tenant_id=source,
            account=account_for(source),
            keys=keys,
            version=version,
            include_secrets=False,
        )
        wait(source, task["id"])
        return MigrationService.open_file(
            tenant_id=source, task_id=task["id"], which="package"
        )[1]

    def import_package(payload, strategy=None):
        task = MigrationService.analyze_upload(
            tenant_id=target,
            account=account_for(target),
            filename="acceptance.zip",
            content=payload,
        )
        strategies = {
            item["key"]: strategy
            for item in task["plan"]["resources"]
            if strategy and strategy in item["allowed"]
        }
        MigrationService.confirm_import(
            tenant_id=target,
            task_id=task["id"],
            strategies=strategies,
            publish=False,
            confirm_overwrite=True,
        )
        return wait(target, task["id"])

    def targets(task):
        return {item["key"]: item["target_id"] for item in task["summary"]["results"]}

    def publish(app_id):
        with session_factory.create_session() as session, session.begin():
            app = session.get(App, app_id)
            workflow = WorkflowService().publish_workflow(
                session=session, app_model=app, account=account_for(target)
            )
            app.workflow_id = workflow.id
            return workflow.id

    def invoke(app_id, *, workflow=False, inputs=None):
        token = f"app-{uuid4().hex}"
        tokens.append(token)
        with session_factory.create_session() as session:
            session.add(
                ApiToken(
                    type=ApiTokenType.APP, token=token, app_id=app_id, tenant_id=target
                )
            )
            session.commit()
        payload = {
            "inputs": inputs or {},
            "response_mode": "blocking",
            "user": f"migration-{stamp}",
        }
        if not workflow:
            payload["query"] = "test"
        response = requests.post(
            "http://nginx/v1/" + ("workflows/run" if workflow else "chat-messages"),
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
            timeout=90,
        )
        assert response.status_code == 200, (response.status_code, response.text[:2000])
        data = response.json()
        if workflow:
            assert data["data"]["status"] == "succeeded", data
            return json.dumps(data["data"]["outputs"], ensure_ascii=False)
        return data["answer"]

    with flask_app.app_context():
        try:
            with session_factory.create_session() as session:
                account = Account(
                    name=f"迁移验收-{stamp}", email=f"migration-{stamp}@example.invalid"
                )
                session.add(account)
                source_tenant = Tenant(name=f"迁移验收源-{stamp}")
                target_tenant = Tenant(name=f"迁移验收目标-{stamp}")
                session.add_all([source_tenant, target_tenant])
                session.flush()
                actor, source, target = account.id, source_tenant.id, target_tenant.id
                session.add_all(
                    [
                        TenantAccountJoin(
                            tenant_id=t, account_id=actor, role=TenantAccountRole.OWNER
                        )
                        for t in (source, target)
                    ]
                )
                session.commit()
            evidence["workspaces"] = {
                "source": source,
                "target": target,
                "account": actor,
                "suffix": stamp,
            }
            tool_app, versions = make_app(
                source,
                "版本锁定子流程",
                [
                    ("v1", value_graph("BOUND-V1")),
                    ("v3", value_graph("LATEST-V3")),
                    ("draft", value_graph("DRAFT-ONLY")),
                ],
            )
            provider = make_tool(source, tool_app, "lookup")
            caller, _ = make_app(
                source,
                "版本验收 Chatflow",
                [("draft", caller_graph(provider, "lookup"))],
                mode=AppMode.ADVANCED_CHAT,
            )
            occupied, _ = make_app(
                target, "重名占位", [("v1", value_graph("OCCUPIED"))]
            )
            make_tool(target, occupied, "lookup")
            skill = SkillManagementService().create_skill(
                tenant_id=source,
                user_id=actor,
                payload=SkillCreatePayload(
                    name=f"migration-{stamp}",
                    display_name="验收技能",
                    description="迁移恢复草稿",
                ),
            )
            package = export(
                [f"app:{caller}", f"skill:{skill['id']}"], ExportVersion.PUBLISHED
            )
            reader = PackageReader.open(package)
            resource = reader.manifest.resource(f"app:{tool_app}")
            check(
                "导出工具绑定版本而非最新发布版",
                resource.meta["workflow_id"] == versions["v1"],
            )
            first = import_package(package)
            mapping = targets(first)
            with session_factory.create_session() as session:
                tool = session.get(
                    WorkflowToolProvider, mapping[f"workflow_tool:{provider}"]
                )
                draft = session.scalar(
                    select(Workflow).where(
                        Workflow.app_id == mapping[f"app:{caller}"],
                        Workflow.version == "draft",
                    )
                )
                called = next(
                    n["data"]
                    for n in draft.graph_dict["nodes"]
                    if n["data"]["type"] == "tool"
                )
                check(
                    "同名工具的 ID 和 tool_name 一起改写",
                    tool.name == "lookup_2"
                    and called["provider_id"] == tool.id
                    and called["tool_name"] == tool.name,
                )
                check(
                    "技能草稿真实恢复",
                    session.scalar(
                        select(SkillDraftFile.id).where(
                            SkillDraftFile.skill_id == mapping[f"skill:{skill['id']}"],
                            SkillDraftFile.path == "SKILL.md",
                        )
                    )
                    is not None,
                )
            live_id = publish(mapping[f"app:{caller}"])
            answer = invoke(mapping[f"app:{caller}"])
            check(
                "迁移后的 Chatflow 实际调用绑定版本",
                "BOUND-V1" in answer and "LATEST-V3" not in answer,
                answer=answer,
            )
            repeated = import_package(package)
            check(
                "重复迁移复用资源且生成覆盖备份",
                targets(repeated) == mapping and repeated["has_backup"],
            )
            with session_factory.create_session() as session:
                check(
                    "默认覆盖只更新草稿",
                    session.get(App, mapping[f"app:{caller}"]).workflow_id == live_id,
                )
            copied = import_package(package, "copy")
            copied_mapping = targets(copied)
            check(
                "副本使用独立工具",
                copied_mapping[f"workflow_tool:{provider}"]
                != mapping[f"workflow_tool:{provider}"],
            )
            publish(copied_mapping[f"app:{caller}"])
            check(
                "副本 Chatflow 实际调用成功",
                "BOUND-V1" in invoke(copied_mapping[f"app:{caller}"]),
            )
            reused = import_package(package, "skip")
            check("创建副本不改变原件血缘", targets(reused) == mapping)

            split_package = export(
                [f"app:{caller}", f"app:{tool_app}"], ExportVersion.DRAFT
            )
            split_reader = PackageReader.open(split_package)
            snapshot_id = split_reader.manifest.resource(
                f"workflow_tool:{provider}"
            ).meta["app_id"]
            check(
                "草稿与工具历史版本分别导出",
                snapshot_id != tool_app
                and split_reader.manifest.resource(f"app:{snapshot_id}").meta[
                    "workflow_id"
                ]
                == versions["v1"]
                and split_reader.manifest.resource(f"app:{tool_app}").meta[
                    "workflow_id"
                ]
                == versions["draft"],
            )
            split_import = import_package(split_package)
            split_mapping = targets(split_import)
            with session_factory.create_session() as session:
                snapshot_tool = session.get(
                    WorkflowToolProvider, split_mapping[f"workflow_tool:{provider}"]
                )
                check(
                    "工具绑定到实际导入的历史版本副本",
                    snapshot_tool.app_id == split_mapping[f"app:{snapshot_id}"],
                )
            publish(split_mapping[f"app:{caller}"])
            check(
                "拆分版本后 Chatflow 仍执行绑定版本",
                "BOUND-V1" in invoke(split_mapping[f"app:{caller}"]),
            )

            pb, pc, ps = str(uuid4()), str(uuid4()), str(uuid4())
            b, _ = make_app(
                source,
                "循环 B",
                [
                    ("v1", cycle_graph(pc, "cycle_c", "CYCLE-B")),
                    ("draft", value_graph("UNUSED")),
                ],
            )
            c, _ = make_app(
                source,
                "循环 C",
                [
                    ("v1", cycle_graph(pb, "cycle_b", "CYCLE-C")),
                    ("draft", value_graph("UNUSED")),
                ],
            )
            own, _ = make_app(
                source,
                "自引用",
                [
                    ("v1", cycle_graph(ps, "self_call", "SELF-STOP")),
                    ("draft", value_graph("UNUSED")),
                ],
            )
            make_tool(source, b, "cycle_b", provider_id=pb, parameter=True)
            make_tool(source, c, "cycle_c", provider_id=pc, parameter=True)
            make_tool(source, own, "self_call", provider_id=ps, parameter=True)
            cycle_root, _ = make_app(
                source,
                "循环 Chatflow",
                [("draft", caller_graph(pb, "cycle_b", "go"))],
                mode=AppMode.ADVANCED_CHAT,
            )
            self_root, _ = make_app(
                source,
                "自引用 Chatflow",
                [("draft", caller_graph(ps, "self_call", "go"))],
                mode=AppMode.ADVANCED_CHAT,
            )
            cycle_package = export(
                [f"app:{cycle_root}", f"app:{self_root}"], ExportVersion.PUBLISHED
            )
            cycles = import_package(cycle_package)
            cycle_mapping = targets(cycles)
            for source_app, called_provider in [(b, pc), (c, pb), (own, ps)]:
                with session_factory.create_session() as session:
                    app = session.get(App, cycle_mapping[f"app:{source_app}"])
                    published = session.get(Workflow, app.workflow_id)
                    called = next(
                        n["data"]
                        for n in published.graph_dict["nodes"]
                        if n["data"]["type"] == "tool"
                    )
                    check(
                        f"循环发布版引用重连-{source_app[:8]}",
                        called["provider_id"]
                        == cycle_mapping[f"workflow_tool:{called_provider}"],
                    )
            publish(cycle_mapping[f"app:{cycle_root}"])
            publish(cycle_mapping[f"app:{self_root}"])
            check(
                "循环依赖 Chatflow 有限调用成功",
                "CYCLE-C" in invoke(cycle_mapping[f"app:{cycle_root}"]),
            )
            check(
                "反向循环工作流有限调用成功",
                "CYCLE-B"
                in invoke(
                    cycle_mapping[f"app:{c}"], workflow=True, inputs={"step": "go"}
                ),
            )
            check(
                "自引用 Chatflow 有限调用成功",
                "SELF-STOP" in invoke(cycle_mapping[f"app:{self_root}"]),
            )
            evidence["passed"] = True
        finally:
            # 验收资源保留供复核；临时调用密钥全部撤销，不输出其内容。
            if tokens:
                with session_factory.create_session() as session:
                    session.execute(delete(ApiToken).where(ApiToken.token.in_(tokens)))
                    session.commit()
            result_path.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(
                json.dumps(
                    {
                        "passed": evidence["passed"],
                        "checks": len(evidence["checks"]),
                        "result": str(result_path),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        required=True,
        help="确认在当前测试部署创建隔离验收资源",
    )
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    main(args.result)
