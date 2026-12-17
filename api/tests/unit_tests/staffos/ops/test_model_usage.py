import json
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from staffos.ops import OpsRange, OpsService, model_usage
from staffos.ops.models import OpsModelHourlyStat
from staffos.ops.rollup import rollup_hour

from . import factories as f

HOUR = datetime(2026, 10, 30, 8, 0, 0)
NOW = datetime(2026, 10, 30, 9, 40, 0)
QWEN = ("langgenius/openai_api_compatible/openai_api_compatible", "qwen3")
GPT = ("langgenius/openai/openai", "gpt-4o")


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


def _seed(session: Session) -> None:
    at = HOUR + timedelta(minutes=10)
    chat = f.app(session, "客服", mode="chat", at=at)
    f.message(session, chat, at=at, model=QWEN, tokens=(100, 50), latency=2.0)
    f.message(session, chat, at=at, model=QWEN, error="boom")
    f.message(session, chat, at=at, model=QWEN, invoke_from="debugger")
    # A chatflow message names no model: its calls are its LLM nodes.
    flow = f.app(session, "导购", mode="advanced-chat", at=at)
    f.message(session, flow, at=at)

    workflow_id = f.uuid()
    run = f.workflow_run(session, flow, at=at, type_="chat", workflow_id=workflow_id)
    f.node_execution(
        session,
        run_id=run,
        app_id=flow,
        workflow_id=workflow_id,
        node_id="llm1",
        at=at,
        node_type="llm",
        process_data=json.dumps({"model_mode": "chat", "model_provider": GPT[0], "model_name": GPT[1]}),
        metadata=json.dumps({"total_tokens": 300}),
        elapsed=4.0,
    )
    # Offloaded process_data, cut mid-way: the two keys are still legible.
    f.node_execution(
        session,
        run_id=run,
        app_id=flow,
        workflow_id=workflow_id,
        node_id="llm2",
        at=at,
        node_type="question-classifier",
        process_data=f'{{"model_provider": "{GPT[0]}", "model_name": "{GPT[1]}", "prompts": [{{"text": "trunc',
        status="exception",
    )
    f.node_execution(session, run_id=run, app_id=flow, workflow_id=workflow_id, node_id="end", at=at, node_type="end")

    agent_id, _ = f.agent(session, "审查员", at=at)
    snapshot = f.config_snapshot(session, agent_id, provider=QWEN[0], model=QWEN[1], at=at)
    agent_run = f.workflow_run(session, flow, at=at, workflow_id=workflow_id, triggered_from="schedule")
    f.node_execution(
        session,
        run_id=agent_run,
        app_id=flow,
        workflow_id=workflow_id,
        node_id="agent1",
        at=at,
        process_data=json.dumps({"agent_config_snapshot_id": snapshot}),
        metadata=json.dumps({"agent_log": {"agent_backend": {"usage": {"total_tokens": 9000}}}}),
        elapsed=600.0,
    )
    # A snapshot that is gone: counted, but under no model.
    f.node_execution(
        session,
        run_id=agent_run,
        app_id=flow,
        workflow_id=workflow_id,
        node_id="agent2",
        at=at,
        process_data=json.dumps({"agent_config_snapshot_id": f.uuid()}),
    )


def test_calls_are_attributed_to_their_model(session: Session):
    _seed(session)
    calls = list(model_usage.collect(session, HOUR, HOUR + timedelta(hours=1)))
    by_model: dict[tuple[str, str, str], list[model_usage.Call]] = {}
    for call in calls:
        by_model.setdefault((call.provider, call.model, call.source.value), []).append(call)

    qwen_runs = by_model[(*QWEN, "run")]
    assert len(qwen_runs) == 3  # two messages and the agent node
    assert sum(call.failed for call in qwen_runs) == 1
    assert sum(call.tokens for call in qwen_runs) == 150 + 30 + 9000
    assert len(by_model[(*QWEN, "debugger")]) == 1
    gpt = by_model[(*GPT, "run")]
    assert [call.failed for call in sorted(gpt, key=lambda call: call.failed)] == [False, True]
    assert len(by_model[("", "", "run")]) == 1


def test_rollup_writes_the_hour_and_the_page_reads_it(session: Session):
    _seed(session)
    rollup_hour(session, HOUR)
    rollup_hour(session, HOUR)  # idempotent

    assert session.scalar(sa.select(sa.func.count()).select_from(OpsModelHourlyStat)) == 4
    result = OpsService.models(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, now=NOW)
    rows = {(row["provider"], row["model"]): row for row in result["data"]}
    assert result["data"][0]["model"] == "qwen3"
    assert rows[QWEN]["calls"] == 3
    assert rows[QWEN]["failure_rate"] == round(1 / 3, 4)
    assert rows[GPT]["failed"] == 1
    assert rows[("", "")]["calls"] == 1

    with_debug = OpsService.models(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=True, now=NOW)
    assert next(row for row in with_debug["data"] if row["model"] == "qwen3")["calls"] == 4
