from datetime import datetime

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.orm import Session

from staffos.ops import alerts, settings
from staffos.ops.models import OpsSettings

from . import factories as f

NOW = datetime(2026, 10, 30, 9, 40, 0)


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


def test_a_workspace_without_settings_gets_phase_one_behaviour(session: Session):
    thresholds, notification = settings.load(session, f.TENANT)
    assert thresholds == settings.DEFAULT_THRESHOLDS
    assert (thresholds.failure_min, thresholds.failure_rate, thresholds.stuck_minutes) == (10, 0.2, 30)
    assert notification.enabled is False
    assert notification.recipients is None


def test_only_changed_thresholds_are_stored(session: Session):
    changed = settings.Thresholds(failure_min=3, queue_backlog=500)
    settings.save(
        session,
        f.TENANT,
        thresholds=changed,
        notification=settings.Notification(enabled=True, min_severity="warning"),
        account_id=f.USER,
    )
    session.flush()

    row = session.scalar(sa.select(OpsSettings).where(OpsSettings.tenant_id == f.TENANT))
    assert row is not None
    assert row.thresholds == {"failure_min": 3, "queue_backlog": 500}
    thresholds, notification = settings.load(session, f.TENANT)
    assert thresholds.failure_min == 3
    assert thresholds.failure_rate == settings.DEFAULT_THRESHOLDS.failure_rate
    assert (notification.enabled, notification.min_severity) == (True, "warning")


def test_a_stored_value_out_of_range_falls_back_to_its_default():
    thresholds = settings.thresholds_of({"failure_min": 0, "queue_backlog": 7, "gone": 1})
    assert thresholds.failure_min == settings.DEFAULT_THRESHOLDS.failure_min
    assert thresholds.queue_backlog == 7


def test_ranges_are_enforced_on_save():
    with pytest.raises(ValidationError):
        settings.Thresholds(stuck_minutes=1)
    with pytest.raises(ValidationError):
        settings.Notification(min_severity="loud")


def test_rules_follow_the_thresholds():
    catalog = {("app", "w1"): {"type": "app", "id": "w1", "name": "比价", "mode": "workflow"}}
    recent = {("app", "w1"): {"runs": 4, "failed": 3, "hist": None}}
    assert alerts.subject_alerts(recent, {}, catalog) == []
    lenient = settings.Thresholds(failure_min=3, failure_rate=0.5)
    assert [a["kind"] for a in alerts.subject_alerts(recent, {}, catalog, lenient)] == ["failure_spike"]
