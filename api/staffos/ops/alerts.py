"""Alert rules, evaluated over the hourly table, the live snapshot and the probes.

The rules are pure: given the numbers and the thresholds, which conditions hold right now. What
happens to an alert over time -- when it started, who took it, whether it is silenced, when it
cleared -- is ``staffos.ops.alert_store``'s, keyed by the ``fingerprint`` computed here.

Thresholds come from the workspace's settings (``staffos.ops.settings``), whose defaults are the
constants phase one shipped with. Every rate rule has a minimum sample, so two failures out of
three on a quiet afternoon do not page anybody.

Each alert names *what* and *how much*; the frontend (and the notification email) turns ``kind``
and ``values`` into a sentence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from . import histogram
from .settings import DEFAULT_THRESHOLDS, Thresholds

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"
_SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2}

SEVERITY_RANK = _SEVERITY_ORDER

#: What, besides the rule and the subject, tells two alerts of the same rule apart: the run that is
#: stuck, the queue that is backed up. Values that only say *how bad* (counts, minutes) are left out,
#: or every evaluation would look like a new alert.
_DISCRIMINATORS = ("run_id", "session_id", "queue", "component", "app_id")


def _alert(kind: str, severity: str, *, subject: Mapping[str, Any] | None = None, **values: Any) -> dict[str, Any]:
    alert = {"kind": kind, "severity": severity, "subject": dict(subject) if subject else None, "values": values}
    alert["fingerprint"] = fingerprint(alert)
    return alert


def fingerprint(alert: Mapping[str, Any]) -> str:
    """Which condition an alert is, stable across evaluations while the condition holds."""
    parts = [str(alert["kind"])]
    subject = alert.get("subject")
    if subject:
        parts.append(f"{subject['type']}:{subject['id']}")
    values = alert.get("values") or {}
    for key in _DISCRIMINATORS:
        if values.get(key) is not None:
            parts.append(f"{key}:{values[key]}")
    return "|".join(parts)[:255]


def subject_alerts(
    recent: Mapping[tuple[str, str], Mapping[str, Any]],
    baseline: Mapping[tuple[str, str], Mapping[str, Any]],
    catalog: Mapping[tuple[str, str], Mapping[str, Any]],
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> list[dict[str, Any]]:
    """Failure spikes and latency regressions, per subject.

    ``recent`` is the last two hours, ``baseline`` the last seven days, both keyed by
    ``(subject_type, subject_id)`` and holding ``runs``, ``failed`` and ``hist``. Subjects that are
    not in ``catalog`` -- deleted, or a workflow-local agent with no page of its own -- have nowhere
    to send the reader, so they raise nothing.
    """
    alerts: list[dict[str, Any]] = []
    for key, stats in recent.items():
        subject = catalog.get(key)
        if subject is None:
            continue
        runs = int(stats.get("runs", 0))
        failed = int(stats.get("failed", 0))
        if failed >= thresholds.failure_min and runs and failed / runs >= thresholds.failure_rate:
            alerts.append(_alert("failure_spike", CRITICAL, subject=subject, failed=failed, runs=runs))

        if runs >= thresholds.latency_min_runs:
            p95 = histogram.percentile(stats.get("hist") or histogram.empty(), 0.95)
            base = baseline.get(key)
            base_p95 = histogram.percentile(base.get("hist") or histogram.empty(), 0.95) if base else None
            if p95 is not None and base_p95 and p95 >= base_p95 * thresholds.latency_factor:
                alerts.append(
                    _alert(
                        "latency_regression", WARNING, subject=subject, p95=round(p95, 2), baseline=round(base_p95, 2)
                    )
                )
    return alerts


def live_alerts(
    live: Mapping[str, Any],
    catalog: Mapping[tuple[str, str], Mapping[str, Any]],
    now_ts: int,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []

    for run in live["workflows"]["stuck"]:
        subject = catalog.get(("app", run["app_id"]))
        if subject is not None:
            alerts.append(
                _alert(
                    "stuck_run",
                    WARNING,
                    subject=subject,
                    run_id=run["run_id"],
                    minutes=run["minutes"],
                    triggered_from=run["triggered_from"],
                )
            )

    for item in live["human_input"]["by_app"]:
        oldest = item.get("oldest_at")
        if oldest is None or now_ts - oldest < thresholds.human_input_wait_minutes * 60:
            continue
        # Forms of an agent's runtime app are listed under the app id; the catalog only knows the
        # agent, so fall back to a subject-less alert rather than drop it.
        subject = catalog.get(("app", item["app_id"]))
        alerts.append(
            _alert(
                "human_input_backlog",
                WARNING,
                subject=subject,
                app_id=item["app_id"],
                count=item["count"],
                waited_s=now_ts - oldest,
            )
        )

    for queue in live.get("queues") or []:
        if queue["length"] >= thresholds.queue_backlog:
            alerts.append(_alert("queue_backlog", WARNING, queue=queue["queue"], length=queue["length"]))

    managed = live["managed"]
    oldest_turn = managed.get("oldest_queued_at")
    if oldest_turn is not None and now_ts - oldest_turn >= thresholds.turn_wait_minutes * 60:
        alerts.append(_alert("turn_backlog", WARNING, count=managed["queued_turns"], waited_s=now_ts - oldest_turn))

    for stopped in managed["budget_stopped"]:
        subject = catalog.get(("agent", stopped["agent_id"]))
        alerts.append(
            _alert(
                "budget_stopped",
                INFO,
                subject=subject,
                session_id=stopped["session_id"],
                title=stopped["title"],
                stopped_at=stopped["stopped_at"],
            )
        )
    return alerts


def health_alerts(components: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    for component in components:
        status = component["status"]
        if status == "down":
            alerts.append(_alert("component_down", CRITICAL, component=component["component"]))
        elif status == "slow":
            alerts.append(
                _alert(
                    "component_slow",
                    WARNING,
                    component=component["component"],
                    latency_ms=component.get("latency_ms"),
                    age_s=component.get("age_s"),
                )
            )
    return alerts


def ordered(alerts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(alerts, key=lambda alert: _SEVERITY_ORDER.get(alert["severity"], 9))


def subject_status(alerts: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], str]:
    """The worst severity raised against each subject, for the status column of the table."""
    worst: dict[tuple[str, str], str] = {}
    for alert in alerts:
        subject = alert.get("subject")
        if not subject:
            continue
        key = (subject["type"], subject["id"])
        current = worst.get(key)
        if current is None or _SEVERITY_ORDER[alert["severity"]] < _SEVERITY_ORDER[current]:
            worst[key] = alert["severity"]
    return worst
