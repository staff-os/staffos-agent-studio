"""Stop a workflow run from the operations overview.

Upstream stops a run by its *task id*, a per-request uuid that is never stored with the run; the
console's stop button works only for the tab that started the run, which still holds the id. A run
the overview reports as stuck was usually started by a schedule, a webhook or another person, so
nobody has it. Two pieces close the gap:

* ``remember_task`` listens on ``workflow.run_started`` -- one line in upstream's
  ``WorkflowPersistenceLayer`` (injection point 184), emitted for workflow and chatflow runs
  alike -- and keeps ``run id -> task id`` in Redis for as long as the overview looks at running
  runs (48 hours).
* ``stop_run`` sends upstream's two stop signals (the legacy stop flag and the graph-engine command
  channel) under that task id, exactly as the console's stop endpoint does. The engine then ends
  the run and records it as stopped, nodes included.

When there is no engine to receive the signal -- the worker running it died, or it started before
this was deployed -- the run stays "running" forever. ``force`` is for that case: it ends the
record (status ``stopped``, the running nodes with it) without waiting for an engine. If an engine
*is* still running it, it will overwrite the record when it finishes, which is the truth anyway.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.app.apps.base_app_queue_manager import AppQueueManager
from core.app.apps.execution_coordinator import send_abort_command
from extensions.ext_redis import redis_client
from graphon.enums import WorkflowExecutionStatus, WorkflowNodeExecutionStatus
from models.workflow import WorkflowNodeExecutionModel, WorkflowRun

logger = logging.getLogger(__name__)

_TASK_KEY = "staffos:ops:run-task:"
#: As long as ``staffos.ops.live`` reports a running run.
_TASK_TTL = timedelta(hours=48)
FORCED_ERROR = "Stopped from the operations overview."


def remember_task(*, workflow_run_id: str, task_id: str, **_: Any) -> None:
    """``workflow.run_started`` handler. Called on every run, so it does one SET and nothing else."""
    if workflow_run_id and task_id:
        redis_client.set(_TASK_KEY + str(workflow_run_id), str(task_id), ex=int(_TASK_TTL.total_seconds()))


def task_of(workflow_run_id: str) -> str | None:
    raw = redis_client.get(_TASK_KEY + workflow_run_id)
    if raw is None:
        return None
    return raw.decode() if isinstance(raw, bytes) else str(raw)


def stop_run(session: Session, *, tenant_id: str, run_id: str, force: bool, now: datetime) -> dict[str, Any] | None:
    """``None`` when the run is not in this workspace. Otherwise what was done:

    ``signalled``  the stop signals went out under the run's task id;
    ``forced``     the record was ended here;
    ``status``     the run's status afterwards, as stored.
    """
    run = session.scalar(sa.select(WorkflowRun).where(WorkflowRun.id == run_id, WorkflowRun.tenant_id == tenant_id))
    if run is None:
        return None
    if run.status != WorkflowExecutionStatus.RUNNING:
        return {"signalled": False, "forced": False, "status": str(run.status)}

    task_id = task_of(run_id)
    signalled = False
    if task_id:
        AppQueueManager.set_stop_flag_no_user_check(task_id)
        send_abort_command(task_id, redis=redis_client)
        signalled = True

    forced = False
    if force:
        run.status = WorkflowExecutionStatus.STOPPED
        run.error = FORCED_ERROR
        run.finished_at = now
        run.elapsed_time = max((now - run.created_at).total_seconds(), 0.0) if run.created_at else 0.0
        session.execute(
            sa.update(WorkflowNodeExecutionModel)
            .where(
                WorkflowNodeExecutionModel.workflow_run_id == run_id,
                WorkflowNodeExecutionModel.status == WorkflowNodeExecutionStatus.RUNNING,
            )
            .values(status=WorkflowNodeExecutionStatus.STOPPED, error=FORCED_ERROR, finished_at=now)
        )
        forced = True
    logger.info("staffos ops: stop run %s (signalled=%s, forced=%s)", run_id, signalled, forced)
    return {"signalled": signalled, "forced": forced, "status": str(run.status)}
