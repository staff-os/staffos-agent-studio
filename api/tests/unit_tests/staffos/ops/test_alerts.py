from staffos.ops import alerts, histogram

AGENT = {"type": "agent", "id": "a1", "name": "审查员", "mode": "agent"}
APP = {"type": "app", "id": "w1", "name": "比价", "mode": "workflow"}
CATALOG = {("agent", "a1"): AGENT, ("app", "w1"): APP}


def _hist(seconds: float, count: int) -> list[int]:
    hist = histogram.empty()
    for _ in range(count):
        histogram.add(hist, seconds)
    return hist


def _empty_live(**overrides):
    live = {
        "workflows": {"stuck": []},
        "human_input": {"by_app": []},
        "managed": {"queued_turns": 0, "oldest_queued_at": None, "budget_stopped": []},
        "queues": [],
    }
    live.update(overrides)
    return live


class TestFailureSpike:
    def test_raised_at_the_threshold(self):
        recent = {("agent", "a1"): {"runs": 50, "failed": 10, "hist": None}}
        found = alerts.subject_alerts(recent, {}, CATALOG)
        assert [(a["kind"], a["severity"]) for a in found] == [("failure_spike", alerts.CRITICAL)]
        assert found[0]["values"] == {"failed": 10, "runs": 50}
        assert found[0]["subject"]["id"] == "a1"

    def test_needs_a_minimum_number_of_failures(self):
        recent = {("agent", "a1"): {"runs": 9, "failed": 9, "hist": None}}
        assert alerts.subject_alerts(recent, {}, CATALOG) == []

    def test_subjects_not_in_the_catalog_raise_nothing(self):
        recent = {("agent", "gone"): {"runs": 20, "failed": 20, "hist": None}}
        assert alerts.subject_alerts(recent, {}, CATALOG) == []


class TestLatencyRegression:
    def test_raised_when_p95_doubles(self):
        recent = {("app", "w1"): {"runs": 20, "failed": 0, "hist": _hist(25, 20)}}
        baseline = {("app", "w1"): {"runs": 200, "failed": 0, "hist": _hist(4, 200)}}
        found = alerts.subject_alerts(recent, baseline, CATALOG)
        assert [a["kind"] for a in found] == ["latency_regression"]

    def test_needs_enough_recent_runs(self):
        recent = {("app", "w1"): {"runs": 19, "failed": 0, "hist": _hist(25, 19)}}
        baseline = {("app", "w1"): {"runs": 200, "failed": 0, "hist": _hist(4, 200)}}
        assert alerts.subject_alerts(recent, baseline, CATALOG) == []


class TestLiveAlerts:
    def test_stuck_runs_and_backlogs(self):
        now = 100_000
        live = _empty_live(
            workflows={"stuck": [{"app_id": "w1", "run_id": "r1", "minutes": 47, "triggered_from": "schedule"}]},
            human_input={
                "by_app": [
                    {"app_id": "w1", "count": 6, "oldest_at": now - 3 * 3600},
                    {"app_id": "w1", "count": 1, "oldest_at": now - 60},
                ]
            },
            managed={
                "queued_turns": 3,
                "oldest_queued_at": now - 600,
                "budget_stopped": [{"agent_id": "a1", "session_id": "s1", "title": "夜班", "stopped_at": now}],
            },
            queues=[{"queue": "workflow", "length": 150}, {"queue": "dataset", "length": 2}],
        )
        kinds = [a["kind"] for a in alerts.live_alerts(live, CATALOG, now)]
        assert kinds == ["stuck_run", "human_input_backlog", "queue_backlog", "turn_backlog", "budget_stopped"]

    def test_no_queue_lengths_raises_nothing(self):
        assert alerts.live_alerts(_empty_live(queues=None), CATALOG, 0) == []


def test_health_alerts_and_ordering():
    found = alerts.health_alerts(
        [
            {"component": "redis", "status": "ok"},
            {"component": "plugin_daemon", "status": "slow", "latency_ms": 800},
            {"component": "database", "status": "down"},
            {"component": "agent_backend", "status": "unknown"},
        ]
    )
    ordered = alerts.ordered([{"kind": "budget_stopped", "severity": alerts.INFO, "subject": None}, *found])
    assert [a["kind"] for a in ordered] == ["component_down", "component_slow", "budget_stopped"]


def test_subject_status_keeps_the_worst():
    status = alerts.subject_status(
        [
            {"severity": alerts.WARNING, "subject": APP},
            {"severity": alerts.CRITICAL, "subject": APP},
            {"severity": alerts.INFO, "subject": AGENT},
            {"severity": alerts.CRITICAL, "subject": None},
        ]
    )
    assert status == {("app", "w1"): alerts.CRITICAL, ("agent", "a1"): alerts.INFO}
