"""The rollup against the full-schema SQLite database: what each source counts as, and for whom.

Every rule in the ``staffos.ops.rollup`` docstring that keeps the workspace totals honest has a
test here, because each is a filter that a refactor could drop without anything else noticing --
the page would just show bigger numbers.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from staffos.ops.models import OpsHourlyStat
from staffos.ops.rollup import epoch, rollup_hour

from . import factories as f

HOUR = datetime(2026, 10, 30, 9, 0, 0)
IN_HOUR = HOUR + timedelta(minutes=20)


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


def _rows(session: Session) -> dict[tuple[str, str, str], OpsHourlyStat]:
    rows = session.scalars(sa.select(OpsHourlyStat)).all()
    return {(row.subject_type, row.subject_id, row.source): row for row in rows}


class TestMessages:
    def test_outcomes_tokens_and_latency(self, session: Session):
        app_id = f.app(session, "问答", mode="chat", at=HOUR)
        f.message(session, app_id, at=IN_HOUR, latency=1.0, tokens=(10, 20))
        f.message(session, app_id, at=IN_HOUR, error="boom", latency=3.0, tokens=(5, 0))
        f.message(session, app_id, at=IN_HOUR, status="error")
        f.message(session, app_id, at=IN_HOUR, status="paused")

        rollup_hour(session, HOUR)

        row = _rows(session)[("app", app_id, "app")]
        assert (row.runs, row.succeeded, row.failed, row.paused) == (4, 1, 2, 1)
        assert row.total_tokens == 10 + 20 + 5 + 0 + 10 + 20 + 10 + 20
        assert row.latency_sum == pytest.approx(1.0 + 3.0 + 1.0 + 1.0)
        assert sum(row.latency_hist or []) == 4
        assert row.tenant_id == f.TENANT

    def test_runtime_app_messages_belong_to_the_agent(self, session: Session):
        agent_id, app_id = f.agent(session, "合同审查", at=HOUR)
        assert app_id is not None
        f.message(session, app_id, at=IN_HOUR)

        rollup_hour(session, HOUR)

        assert list(_rows(session)) == [("agent", agent_id, "app")]

    def test_debugger_and_trigger_are_their_own_sources(self, session: Session):
        app_id = f.app(session, "问答", mode="chat", at=HOUR)
        f.message(session, app_id, at=IN_HOUR, invoke_from="debugger")
        f.message(session, app_id, at=IN_HOUR, invoke_from="trigger")
        f.message(session, app_id, at=IN_HOUR, invoke_from="service-api")

        rollup_hour(session, HOUR)

        assert set(_rows(session)) == {("app", app_id, "debugger"), ("app", app_id, "trigger"), ("app", app_id, "app")}

    def test_messages_outside_the_hour_are_not_counted(self, session: Session):
        app_id = f.app(session, "问答", mode="chat", at=HOUR)
        f.message(session, app_id, at=HOUR - timedelta(seconds=1))
        f.message(session, app_id, at=HOUR + timedelta(hours=1))

        rollup_hour(session, HOUR)

        assert _rows(session) == {}


class TestWorkflowRuns:
    def test_only_finished_runs_count(self, session: Session):
        app_id = f.app(session, "比价", at=HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR, status="succeeded", elapsed=2, tokens=100)
        f.workflow_run(session, app_id, at=IN_HOUR, status="partial-succeeded", elapsed=4, tokens=50)
        f.workflow_run(session, app_id, at=IN_HOUR, status="failed")
        f.workflow_run(session, app_id, at=IN_HOUR, status="stopped")
        f.workflow_run(session, app_id, at=IN_HOUR, status="running")
        f.workflow_run(session, app_id, at=IN_HOUR, status="scheduled")

        rollup_hour(session, HOUR)

        row = _rows(session)[("app", app_id, "app")]
        assert (row.runs, row.succeeded, row.failed, row.stopped) == (4, 2, 1, 1)

    def test_chatflow_runs_are_counted_by_their_message_not_twice(self, session: Session):
        app_id = f.app(session, "客服", mode="advanced-chat", at=HOUR)
        f.message(session, app_id, at=IN_HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR, type_="chat")

        rollup_hour(session, HOUR)

        assert _rows(session)[("app", app_id, "app")].runs == 1

    def test_triggers_and_debug_runs_get_their_sources(self, session: Session):
        app_id = f.app(session, "日报", at=HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR, triggered_from="schedule")
        f.workflow_run(session, app_id, at=IN_HOUR, triggered_from="webhook")
        f.workflow_run(session, app_id, at=IN_HOUR, triggered_from="debugging")
        f.workflow_run(session, app_id, at=IN_HOUR, triggered_from="rag-pipeline-run")

        rollup_hour(session, HOUR)

        rows = _rows(session)
        assert rows[("app", app_id, "trigger")].runs == 2
        assert rows[("app", app_id, "debugger")].runs == 1
        assert ("app", app_id, "app") not in rows

    def test_evaluation_runs_are_not_traffic(self, session: Session):
        app_id = f.app(session, "比价", at=HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR)
        evaluated = f.workflow_run(session, app_id, at=IN_HOUR)
        f.evaluation_item(session, workflow_run_id=evaluated)

        rollup_hour(session, HOUR)

        assert _rows(session)[("app", app_id, "app")].runs == 1


class TestAgentNodes:
    def test_agent_nodes_belong_to_the_bound_agent_of_that_version(self, session: Session):
        agent_id, _ = f.agent(session, "审查员", at=HOUR)
        other_agent, _ = f.agent(session, "旧版审查员", at=HOUR)
        app_id = f.app(session, "合同流程", at=HOUR)
        workflow_id = f.uuid()
        f.agent_binding(
            session, app_id=app_id, workflow_id=workflow_id, version="v2", node_id="n1", agent_id=agent_id, at=HOUR
        )
        f.agent_binding(
            session, app_id=app_id, workflow_id=workflow_id, version="v1", node_id="n1", agent_id=other_agent, at=HOUR
        )
        run_id = f.workflow_run(session, app_id, at=IN_HOUR, workflow_id=workflow_id, version="v2")
        f.node_execution(
            session,
            run_id=run_id,
            app_id=app_id,
            workflow_id=workflow_id,
            node_id="n1",
            at=IN_HOUR,
            status="exception",
            metadata=json.dumps({"agent_log": {"agent_backend": {"usage": {"total_tokens": 42}}}}),
        )

        rollup_hour(session, HOUR)

        rows = _rows(session)
        node = rows[("agent", agent_id, "workflow")]
        assert (node.runs, node.failed, node.total_tokens) == (1, 1, 42)
        assert ("agent", other_agent, "workflow") not in rows
        # The workflow run itself still counts against the workflow app.
        assert rows[("app", app_id, "app")].runs == 1

    def test_agent_nodes_of_an_evaluation_run_are_not_counted(self, session: Session):
        agent_id, _ = f.agent(session, "审查员", at=HOUR)
        app_id = f.app(session, "合同流程", at=HOUR)
        workflow_id = f.uuid()
        f.agent_binding(
            session, app_id=app_id, workflow_id=workflow_id, version="v1", node_id="n1", agent_id=agent_id, at=HOUR
        )
        run_id = f.workflow_run(session, app_id, at=IN_HOUR, workflow_id=workflow_id, version="v1")
        f.node_execution(session, run_id=run_id, app_id=app_id, workflow_id=workflow_id, node_id="n1", at=IN_HOUR)
        f.evaluation_item(session, workflow_run_id=run_id)

        rollup_hour(session, HOUR)

        assert _rows(session) == {}


class TestManagedTurns:
    def test_finished_turns_count_against_the_sessions_agent(self, session: Session):
        agent_id, _ = f.agent(session, "夜班", at=HOUR)
        session_id = f.managed_session(session, agent_id, at=HOUR)
        f.managed_turn(session, session_id, at=IN_HOUR, done_at=IN_HOUR + timedelta(seconds=7), state="done")
        f.managed_turn(session, session_id, at=IN_HOUR, done_at=IN_HOUR + timedelta(seconds=1), state="failed")
        f.managed_turn(session, session_id, at=IN_HOUR, done_at=IN_HOUR, state="queued")

        rollup_hour(session, HOUR)

        row = _rows(session)[("agent", agent_id, "managed")]
        assert (row.runs, row.succeeded, row.failed) == (2, 1, 1)
        assert row.latency_sum == pytest.approx(8.0)


class TestRecompute:
    def test_recomputing_an_hour_replaces_it(self, session: Session):
        app_id = f.app(session, "比价", at=HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR)
        rollup_hour(session, HOUR)
        rollup_hour(session, HOUR)
        assert _rows(session)[("app", app_id, "app")].runs == 1

        f.workflow_run(session, app_id, at=IN_HOUR)
        rollup_hour(session, HOUR)
        assert _rows(session)[("app", app_id, "app")].runs == 2

    def test_other_hours_are_left_alone(self, session: Session):
        app_id = f.app(session, "比价", at=HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR)
        f.workflow_run(session, app_id, at=IN_HOUR + timedelta(hours=1))
        rollup_hour(session, HOUR)
        rollup_hour(session, HOUR + timedelta(hours=1))

        rollup_hour(session, HOUR)

        assert session.scalar(sa.select(sa.func.count()).select_from(OpsHourlyStat)) == 2


def test_epoch_reads_naive_values_as_utc():
    assert epoch(datetime(1970, 1, 1, 1, 0, 0)) == 3600
