"""The read side over a seeded hourly table and live tables.

The probes and the broker are stubbed -- they reach outside the process -- and the Redis cache is
the unit-test mock, which always misses, so every call computes.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from staffos.ops import OpsRange, OpsService, histogram
from staffos.ops.models import OpsHourlyStat
from staffos.ops.rollup import epoch

from . import factories as f

NOW = datetime(2026, 10, 30, 9, 40, 0)
THIS_HOUR = datetime(2026, 10, 30, 9, 0, 0)


@pytest.fixture(autouse=True)
def no_outside_world(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("staffos.ops.live.queue_lengths", lambda: [{"queue": "workflow", "length": 0}])
    monkeypatch.setattr(
        "staffos.ops.probe.probe_all",
        lambda _now: [{"component": "api", "status": "ok", "latency_ms": 0, "detail": ""}],
    )


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


def _stat(
    session: Session,
    subject_type: str,
    subject_id: str,
    *,
    hour: datetime,
    source: str = "app",
    runs: int = 10,
    failed: int = 0,
    latency: float = 1.0,
    tokens: int = 100,
    tenant_id: str = f.TENANT,
) -> None:
    hist = histogram.empty()
    for _ in range(runs):
        histogram.add(hist, latency)
    f.insert(
        session,
        OpsHourlyStat,
        id=f.uuid(),
        tenant_id=tenant_id,
        bucket_start=hour,
        subject_type=subject_type,
        subject_id=subject_id,
        source=source,
        runs=runs,
        succeeded=runs - failed,
        failed=failed,
        stopped=0,
        paused=0,
        latency_sum=latency * runs,
        latency_hist=hist,
        total_tokens=tokens,
    )


class TestSummary:
    def test_totals_count_top_level_runs_and_compare_with_the_previous_range(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        agent_id, _ = f.agent(session, "审查员", at=NOW)
        _stat(session, "app", app_id, hour=THIS_HOUR, runs=10, failed=2)
        _stat(session, "agent", agent_id, hour=THIS_HOUR, runs=5, source="managed")
        # Inside a workflow: the agent's, not the workspace's.
        _stat(session, "agent", agent_id, hour=THIS_HOUR, runs=7, source="workflow")
        _stat(session, "app", app_id, hour=THIS_HOUR, runs=3, source="debugger")
        _stat(session, "app", app_id, hour=THIS_HOUR - timedelta(hours=30), runs=4)

        result = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, now=NOW)

        current = result["current"]
        assert current["runs"] == 15
        assert current["failed"] == 2
        assert current["success_rate"] == pytest.approx(13 / 15, abs=1e-4)
        assert current["active_subjects"] == 2
        assert current["total_subjects"] == 2
        assert result["previous"]["runs"] == 4

    def test_debug_runs_are_added_on_request(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        _stat(session, "app", app_id, hour=THIS_HOUR, runs=10)
        _stat(session, "app", app_id, hour=THIS_HOUR, runs=3, source="debugger")

        result = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=True, now=NOW)

        assert result["current"]["runs"] == 13

    def test_other_workspaces_are_invisible(self, session: Session):
        app_id = f.app(session, "比价", at=NOW, tenant_id=f.OTHER_TENANT)
        _stat(session, "app", app_id, hour=THIS_HOUR, tenant_id=f.OTHER_TENANT)

        result = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, now=NOW)

        assert result["current"]["runs"] == 0
        assert result["current"]["total_subjects"] == 0

    def test_active_users_from_messages_and_runs(self, session: Session):
        app_id = f.app(session, "问答", mode="chat", at=NOW)
        someone = f.uuid()
        f.message(session, app_id, at=NOW - timedelta(minutes=5), end_user=someone)
        f.message(session, app_id, at=NOW - timedelta(minutes=4), end_user=someone)
        f.workflow_run(session, app_id, at=NOW - timedelta(minutes=3), created_by=f.uuid())

        result = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, now=NOW)

        assert result["current"]["active_users"] == 2

    def test_active_users_are_not_counted_over_a_month(self, session: Session):
        result = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.MONTH, include_debugger=False, now=NOW)
        assert result["current"]["active_users"] is None


class TestTrends:
    def test_one_point_per_hour_with_empty_hours_filled(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        _stat(session, "app", app_id, hour=THIS_HOUR, runs=6)

        result = OpsService.trends(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )

        assert result["granularity"] == "hour"
        assert len(result["points"]) == 24
        assert result["points"][-1] == {**result["points"][-1], "t": epoch(THIS_HOUR), "runs": 6}
        assert result["points"][0]["runs"] == 0

    def test_days_follow_the_viewers_timezone(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        # 17:00 UTC on the 29th is 01:00 on the 30th in Shanghai.
        _stat(session, "app", app_id, hour=datetime(2026, 10, 29, 17, 0), runs=4)
        _stat(session, "app", app_id, hour=datetime(2026, 10, 29, 15, 0), runs=1)

        result = OpsService.trends(
            session, tenant_id=f.TENANT, range_=OpsRange.WEEK, include_debugger=False, timezone="Asia/Shanghai", now=NOW
        )

        by_t = {point["t"]: point["runs"] for point in result["points"]}
        shanghai_30th = epoch(datetime(2026, 10, 29, 16, 0))
        shanghai_29th = epoch(datetime(2026, 10, 28, 16, 0))
        assert by_t[shanghai_30th] == 4
        assert by_t[shanghai_29th] == 1


class TestSubjects:
    def test_lists_apps_and_agents_but_not_runtime_apps_or_pipelines(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        f.app(session, "知识管道", mode="rag-pipeline", at=NOW)
        agent_id, runtime_app = f.agent(session, "审查员", at=NOW)

        result = OpsService.subjects(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )

        listed = {(item["type"], item["id"]) for item in result["data"]}
        assert listed == {("app", app_id), ("agent", agent_id)}
        assert ("app", runtime_app) not in listed

    def test_agent_rows_include_calls_from_inside_workflows(self, session: Session):
        agent_id, _ = f.agent(session, "审查员", at=NOW)
        _stat(session, "agent", agent_id, hour=THIS_HOUR, runs=7, source="workflow")
        _stat(session, "agent", agent_id, hour=THIS_HOUR, runs=2, source="app")

        result = OpsService.subjects(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )

        (row,) = result["data"]
        assert row["runs"] == 9
        assert row["series"][-1] == 9
        assert row["last_run_hour"] == epoch(THIS_HOUR)
        assert row["status"] == "ok"

    def test_status_reflects_alerts_and_idleness(self, session: Session):
        failing = f.app(session, "合同流程", at=NOW)
        quiet = f.app(session, "旧版报销", at=NOW)
        _stat(session, "app", failing, hour=THIS_HOUR, runs=40, failed=12)

        result = OpsService.subjects(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )

        status = {item["id"]: item["status"] for item in result["data"]}
        assert status == {failing: "critical", quiet: "idle"}

    def test_only_idle_rows_are_capped(self, session: Session, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr("staffos.ops.service._IDLE_SUBJECT_LIMIT", 1)
        # Edited long ago, so it would have been the first to fall off a cap on the whole list.
        busy = f.app(session, "老流程", at=NOW - timedelta(days=300))
        recent = f.app(session, "新草稿", at=NOW - timedelta(days=1))
        f.app(session, "旧草稿", at=NOW - timedelta(days=30))
        f.app(session, "更旧的草稿", at=NOW - timedelta(days=60))
        _stat(session, "app", busy, hour=THIS_HOUR, runs=3)

        result = OpsService.subjects(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )

        assert {item["id"] for item in result["data"]} == {busy, recent}
        assert result["idle_omitted"] == 2
        summary = OpsService.summary(session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, now=NOW)
        assert summary["current"]["total_subjects"] == 4


class TestLiveAndAlerts:
    def test_stuck_runs_waiting_forms_and_budget_stops(self, session: Session):
        app_id = f.app(session, "比价", at=NOW)
        agent_id, _ = f.agent(session, "夜班", at=NOW)
        f.workflow_run(session, app_id, at=NOW - timedelta(minutes=47), status="running")
        f.workflow_run(session, app_id, at=NOW - timedelta(minutes=5), status="running")
        f.workflow_run(session, app_id, at=NOW - timedelta(days=5), status="running")
        f.human_input_form(session, app_id, at=NOW - timedelta(hours=3), expires=NOW + timedelta(days=1))
        f.human_input_form(session, app_id, at=NOW - timedelta(hours=9), expires=NOW - timedelta(hours=1))
        f.managed_session(session, agent_id, at=NOW - timedelta(hours=1), stop_reason="budget_reached", title="夜班")

        live = OpsService.live(session, tenant_id=f.TENANT, now=NOW)

        assert live["workflows"]["running"] == 2
        assert live["workflows"]["stuck_total"] == 1
        assert live["workflows"]["stuck"][0]["subject"]["name"] == "比价"
        assert live["human_input"]["waiting"] == 1
        assert live["managed"]["budget_stopped"][0]["subject"]["id"] == agent_id

        found = OpsService.alerts(session, tenant_id=f.TENANT, now=NOW)["data"]
        assert [a["kind"] for a in found] == ["stuck_run", "human_input_backlog", "budget_stopped"]

    def test_a_run_is_stuck_only_past_twice_its_apps_usual_p95(self, session: Session):
        # A scheduled agent workflow that normally takes about an hour.
        slow = f.app(session, "晨报", at=NOW)
        _stat(session, "app", slow, hour=THIS_HOUR - timedelta(days=1), source="trigger", runs=10, latency=3000)
        f.workflow_run(session, slow, at=NOW - timedelta(minutes=50), status="running")
        f.workflow_run(session, slow, at=NOW - timedelta(hours=3), status="running")

        live = OpsService.live(session, tenant_id=f.TENANT, now=NOW)

        assert live["workflows"]["running"] == 2
        assert [run["minutes"] for run in live["workflows"]["stuck"]] == [180]
        assert live["workflows"]["stuck_total"] == 1

    def test_live_counts_stay_in_their_workspace(self, session: Session):
        app_id = f.app(session, "比价", at=NOW, tenant_id=f.OTHER_TENANT)
        f.workflow_run(session, app_id, at=NOW - timedelta(minutes=47), status="running", tenant_id=f.OTHER_TENANT)

        live = OpsService.live(session, tenant_id=f.TENANT, now=NOW)

        assert live["workflows"]["running"] == 0
        assert session.scalar(sa.select(sa.func.count()).select_from(OpsHourlyStat)) == 0


class TestAlertActionsAndSettings:
    def _stuck(self, session: Session) -> str:
        app_id = f.app(session, "比价", at=NOW)
        f.workflow_run(session, app_id, at=NOW - timedelta(minutes=47), status="running")
        return f"stuck_run|app:{app_id}"

    def test_acknowledge_then_silence(self, session: Session):
        admin = f.account(session, "值班员", role="admin", at=NOW)
        prefix = self._stuck(session)
        (alert,) = OpsService.alerts(session, tenant_id=f.TENANT, now=NOW)["data"]
        assert alert["fingerprint"].startswith(prefix)
        assert alert["id"] is None

        assert OpsService.act_on_alert(
            session,
            tenant_id=f.TENANT,
            account_id=admin,
            fingerprint=alert["fingerprint"],
            action="acknowledge",
            now=NOW,
        )
        (acknowledged,) = OpsService.alerts(session, tenant_id=f.TENANT, now=NOW)["data"]
        assert acknowledged["acknowledged_by"] == {"id": admin, "name": "值班员"}
        assert acknowledged["first_seen_at"] == epoch(NOW)

        OpsService.act_on_alert(
            session,
            tenant_id=f.TENANT,
            account_id=admin,
            fingerprint=alert["fingerprint"],
            action="silence",
            minutes=60,
            now=NOW,
        )
        result = OpsService.alerts(session, tenant_id=f.TENANT, now=NOW)
        assert result["data"] == []
        assert result["silenced"][0]["silenced_until"] == epoch(NOW + timedelta(hours=1))
        # Silenced is still failing as far as the table is concerned.
        subjects = OpsService.subjects(
            session, tenant_id=f.TENANT, range_=OpsRange.DAY, include_debugger=False, timezone="UTC", now=NOW
        )
        assert subjects["data"][0]["status"] == "warning"

    def test_acting_on_a_cleared_alert_reports_it(self, session: Session):
        assert not OpsService.act_on_alert(
            session,
            tenant_id=f.TENANT,
            account_id=f.USER,
            fingerprint="stuck_run|app:gone",
            action="acknowledge",
            now=NOW,
        )

    def test_custom_stuck_floor_applies_to_live_and_alerts(self, session: Session):
        self._stuck(session)
        admin = f.account(session, "所有者", role="owner", at=NOW)
        from staffos.ops.settings import Notification, Thresholds

        saved = OpsService.update_settings(
            session,
            tenant_id=f.TENANT,
            account_id=admin,
            thresholds=Thresholds(stuck_minutes=60),
            notification=Notification(enabled=True, recipients=[admin, f.uuid()]),
        )
        assert saved["thresholds"]["stuck_minutes"] == 60
        assert saved["defaults"]["stuck_minutes"] == 30
        # Somebody who is not an admin of this workspace cannot be made a recipient.
        assert saved["notification"]["recipients"] == [admin]
        assert [person["id"] for person in saved["admins"]] == [admin]
        assert OpsService.live(session, tenant_id=f.TENANT, now=NOW)["workflows"]["stuck_total"] == 0
        assert OpsService.alerts(session, tenant_id=f.TENANT, now=NOW)["data"] == []
