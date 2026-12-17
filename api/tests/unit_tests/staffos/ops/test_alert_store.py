from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from staffos.ops import alert_store, alerts
from staffos.ops.models import OpsAlert

from . import factories as f

NOW = datetime(2026, 10, 30, 9, 40, 0)
APP = {"type": "app", "id": "w1", "name": "比价", "mode": "workflow"}


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


def spike(failed: int = 12) -> dict:
    return alerts._alert("failure_spike", alerts.CRITICAL, subject=APP, failed=failed, runs=40)


def queue() -> dict:
    return alerts._alert("queue_backlog", alerts.WARNING, queue="workflow", length=150)


def test_fingerprint_names_the_condition_not_its_size():
    assert spike(12)["fingerprint"] == spike(30)["fingerprint"] == "failure_spike|app:w1"
    assert queue()["fingerprint"] == "queue_backlog|queue:workflow"


def test_sync_opens_updates_and_resolves(session: Session):
    opened = alert_store.sync(session, f.TENANT, [spike(12), queue()], NOW)
    assert sorted(row.kind for row in opened) == ["failure_spike", "queue_backlog"]

    later = NOW + timedelta(minutes=2)
    assert alert_store.sync(session, f.TENANT, [spike(30)], later) == []

    rows = {row.kind: row for row in session.scalars(sa.select(OpsAlert))}
    assert rows["failure_spike"].first_seen_at == NOW
    assert rows["failure_spike"].last_seen_at == later
    assert rows["failure_spike"].detail["values"]["failed"] == 30
    assert rows["failure_spike"].resolved_at is None
    assert rows["queue_backlog"].resolved_at == later


def test_a_condition_that_returns_is_a_new_occurrence(session: Session):
    alert_store.sync(session, f.TENANT, [spike()], NOW)
    alert_store.sync(session, f.TENANT, [], NOW + timedelta(minutes=2))
    opened = alert_store.sync(session, f.TENANT, [spike()], NOW + timedelta(minutes=4))
    assert len(opened) == 1
    assert session.scalar(sa.select(sa.func.count()).select_from(OpsAlert)) == 2


def test_a_silence_outlives_the_occurrence(session: Session):
    (row,) = alert_store.sync(session, f.TENANT, [spike()], NOW)
    alert_store.silence(row, f.USER, 60, NOW)
    alert_store.sync(session, f.TENANT, [], NOW + timedelta(minutes=10))

    (again,) = alert_store.sync(session, f.TENANT, [spike()], NOW + timedelta(minutes=20))
    assert again.silenced_until == NOW + timedelta(minutes=60)
    assert alert_store.is_silenced(again, NOW + timedelta(minutes=20))

    # Once the hour is up, the next occurrence is loud again.
    alert_store.sync(session, f.TENANT, [], NOW + timedelta(minutes=70))
    (third,) = alert_store.sync(session, f.TENANT, [spike()], NOW + timedelta(minutes=80))
    assert third.silenced_until is None


def test_unsilence_lifts_a_carried_silence(session: Session):
    (row,) = alert_store.sync(session, f.TENANT, [spike()], NOW)
    alert_store.silence(row, f.USER, 24 * 60, NOW)
    alert_store.sync(session, f.TENANT, [], NOW + timedelta(minutes=5))
    alert_store.unsilence(session, f.TENANT, row.fingerprint, NOW + timedelta(minutes=6))
    (again,) = alert_store.sync(session, f.TENANT, [spike()], NOW + timedelta(minutes=7))
    assert again.silenced_until is None


def test_only_the_offered_silence_lengths_are_accepted(session: Session):
    (row,) = alert_store.sync(session, f.TENANT, [spike()], NOW)
    with pytest.raises(ValueError):
        alert_store.silence(row, f.USER, 525_600, NOW)


def test_annotate_attaches_state_and_splits_off_silenced(session: Session):
    acknowledger = f.account(session, "值班员", role="admin", at=NOW)
    spike_row, queue_row = alert_store.sync(session, f.TENANT, [spike(), queue()], NOW)
    alert_store.acknowledge(spike_row, acknowledger, NOW)
    alert_store.silence(queue_row, acknowledger, 60, NOW)
    session.flush()

    unseen = alerts._alert("component_down", alerts.CRITICAL, component="redis")
    active, silenced = alert_store.annotate(session, f.TENANT, [spike(), queue(), unseen], NOW)

    by_kind = {alert["kind"]: alert for alert in active}
    assert by_kind["failure_spike"]["acknowledged_by"] == {"id": acknowledger, "name": "值班员"}
    assert by_kind["failure_spike"]["first_seen_at"] is not None
    # Raised by the page before the beat task saw it: no state yet.
    assert by_kind["component_down"]["id"] is None
    assert [alert["kind"] for alert in silenced] == ["queue_backlog"]
    assert silenced[0]["silenced_by"]["name"] == "值班员"


def test_history_keeps_a_week_and_stays_in_its_workspace(session: Session):
    alert_store.sync(session, f.TENANT, [spike()], NOW - timedelta(days=9))
    alert_store.sync(session, f.TENANT, [], NOW - timedelta(days=8))
    alert_store.sync(session, f.TENANT, [queue()], NOW - timedelta(days=2))
    alert_store.sync(session, f.TENANT, [], NOW - timedelta(days=1))
    alert_store.sync(session, f.OTHER_TENANT, [spike()], NOW)

    history = alert_store.history(session, f.TENANT, NOW)
    assert [item["kind"] for item in history] == ["queue_backlog"]
    assert history[0]["resolved_at"] is not None


def test_a_pair_opened_at_once_is_folded_into_one(session: Session):
    (task_row,) = alert_store.sync(session, f.TENANT, [spike()], NOW)
    # The page opened its own row for the same alert before seeing the task's.
    page_row = alert_store._open(session, f.TENANT, spike(), NOW + timedelta(seconds=1))
    alert_store.acknowledge(page_row, f.USER, NOW + timedelta(seconds=1))
    session.flush()

    alert_store.sync(session, f.TENANT, [spike()], NOW + timedelta(minutes=2))

    open_now = alert_store.open_rows(session, f.TENANT)
    assert list(open_now.values()) == [page_row]
    assert page_row.first_seen_at == NOW
    assert page_row.acknowledged_by == f.USER
    assert task_row.resolved_at is not None
