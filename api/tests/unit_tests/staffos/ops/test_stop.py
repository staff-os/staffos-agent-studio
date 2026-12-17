from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.workflow import WorkflowNodeExecutionModel, WorkflowRun
from staffos.ops import stop

from . import factories as f

NOW = datetime(2026, 10, 30, 9, 40, 0)


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


class FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.values[key] = value
        self.ttl[key] = ex or 0

    def get(self, key: str):
        value = self.values.get(key)
        return value.encode() if value is not None else None


@pytest.fixture
def signals(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(stop, "redis_client", FakeRedis())
    monkeypatch.setattr(
        stop.AppQueueManager, "set_stop_flag_no_user_check", lambda task_id: sent.append(("flag", task_id))
    )

    monkeypatch.setattr(stop, "send_abort_command", lambda task_id, **_kwargs: sent.append(("command", task_id)))
    return sent


def _running(session: Session, tenant_id: str = f.TENANT) -> str:
    app_id = f.app(session, "晨报", at=NOW, tenant_id=tenant_id)
    workflow_id = f.uuid()
    run_id = f.workflow_run(
        session, app_id, at=NOW - timedelta(hours=3), status="running", workflow_id=workflow_id, tenant_id=tenant_id
    )
    f.node_execution(
        session, run_id=run_id, app_id=app_id, workflow_id=workflow_id, node_id="agent1", at=NOW, status="running"
    )
    return run_id


def test_a_remembered_run_is_signalled_under_its_task_id(session: Session, signals):
    run_id = _running(session)
    stop.remember_task(workflow_run_id=run_id, task_id="task-1", tenant_id=f.TENANT)
    assert stop.redis_client.ttl[stop._TASK_KEY + run_id] == 48 * 3600

    result = stop.stop_run(session, tenant_id=f.TENANT, run_id=run_id, force=False, now=NOW)

    assert result == {"signalled": True, "forced": False, "status": "running"}
    assert signals == [("flag", "task-1"), ("command", "task-1")]


def test_force_ends_the_record_when_no_engine_is_listening(session: Session, signals):
    run_id = _running(session)

    result = stop.stop_run(session, tenant_id=f.TENANT, run_id=run_id, force=True, now=NOW)
    session.flush()

    assert result == {"signalled": False, "forced": True, "status": "stopped"}
    assert signals == []
    run = session.get(WorkflowRun, run_id)
    assert run is not None
    assert (run.status, run.error, run.finished_at, run.elapsed_time) == ("stopped", stop.FORCED_ERROR, NOW, 3 * 3600)
    node_status = session.scalar(
        sa.select(WorkflowNodeExecutionModel.status).where(WorkflowNodeExecutionModel.workflow_run_id == run_id)
    )
    assert node_status == "stopped"


@pytest.mark.usefixtures("signals")
def test_a_finished_run_is_left_alone(session: Session):
    app_id = f.app(session, "晨报", at=NOW)
    run_id = f.workflow_run(session, app_id, at=NOW, status="succeeded")
    assert stop.stop_run(session, tenant_id=f.TENANT, run_id=run_id, force=True, now=NOW) == {
        "signalled": False,
        "forced": False,
        "status": "succeeded",
    }


@pytest.mark.usefixtures("signals")
def test_another_workspaces_run_is_not_found(session: Session):
    run_id = _running(session, tenant_id=f.OTHER_TENANT)
    assert stop.stop_run(session, tenant_id=f.TENANT, run_id=run_id, force=True, now=NOW) is None
