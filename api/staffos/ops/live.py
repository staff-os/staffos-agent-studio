"""What is happening in a workspace right now: read at request time, never stored.

Everything here is a small indexed query against the live tables -- runs that have not finished,
forms nobody has answered, turns nobody has picked up -- plus the broker's queue lengths. None of
it goes through the hourly table, which only ever holds finished work.

Bounded on purpose. A workflow that has been "running" for a week is a crashed worker, not a run,
and counting it forever would leave a number on the page that never goes down; anything older
than ``_RUNNING_HORIZON`` is left to the per-app logs, where somebody can look at it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from flask import current_app
from sqlalchemy.orm import Session

from configs import dify_config
from core.workflow.nodes.human_input.enums import HumanInputFormStatus
from models.human_input import HumanInputForm
from models.workflow import WorkflowRun
from staffos.managed.models import (
    ManagedSession,
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)

from . import histogram
from .models import OpsHourlyStat, OpsSubjectType
from .rollup import epoch
from .settings import DEFAULT_THRESHOLDS, Thresholds

logger = logging.getLogger(__name__)

_RUNNING_HORIZON = timedelta(hours=48)
#: A workflow run still running after ``stuck_minutes`` (a threshold, 30 by default) *may* be stuck:
#: it is reported once it has also run for ``stuck_factor`` times its app's usual P95 (over
#: ``_STUCK_BASELINE``). A scheduled agent workflow that always takes an hour is not stuck at
#: minute 31; an app with no history falls back to the floor alone.
_STUCK_BASELINE = timedelta(days=7)
#: Candidates past the floor that are weighed against their app's baseline. Far more than a
#: healthy workspace ever has running past half an hour; the excess is left to the per-app logs.
_STUCK_CANDIDATES = 500
_BUDGET_LOOKBACK = timedelta(hours=24)
_LIST_LIMIT = 10

#: Queues a standard self-hosted worker consumes that carry agent and workflow work. The managed
#: turn queue is configurable, so it is added at read time.
_WATCHED_QUEUES = ("workflow", "workflow_based_app_execution", "schedule_executor", "dataset")


def _ts(value: datetime | None) -> int | None:
    return epoch(value) if value else None


def _running(session: Session, tenant_id: str, now: datetime, thresholds: Thresholds) -> dict[str, Any]:
    floor = timedelta(minutes=thresholds.stuck_minutes)
    base = sa.and_(
        WorkflowRun.tenant_id == tenant_id,
        WorkflowRun.created_at >= now - _RUNNING_HORIZON,
    )
    counts: dict[str, int] = {
        str(status): int(count)
        for status, count in session.execute(
            sa.select(WorkflowRun.status, sa.func.count())
            .where(base, WorkflowRun.status.in_(["running", "scheduled", "paused"]))
            .group_by(WorkflowRun.status)
        ).tuples()
    }
    candidates = session.execute(
        sa.select(WorkflowRun.id, WorkflowRun.app_id, WorkflowRun.triggered_from, WorkflowRun.created_at)
        .where(base, WorkflowRun.status == "running", WorkflowRun.created_at < now - floor)
        .order_by(WorkflowRun.created_at)
        .limit(_STUCK_CANDIDATES)
    ).all()
    limits = stuck_limits(session, tenant_id, {str(row.app_id) for row in candidates}, now, thresholds)
    stuck_rows = [row for row in candidates if now - row.created_at >= limits.get(str(row.app_id), floor)]
    return {
        "running": int(counts.get("running", 0)) + int(counts.get("scheduled", 0)),
        "paused": int(counts.get("paused", 0)),
        "stuck_total": len(stuck_rows),
        "stuck": [
            {
                "run_id": str(row.id),
                "app_id": str(row.app_id),
                "triggered_from": str(row.triggered_from),
                "started_at": _ts(row.created_at),
                "minutes": int((now - row.created_at).total_seconds() // 60),
            }
            for row in stuck_rows[:_LIST_LIMIT]
        ],
    }


def stuck_limits(
    session: Session,
    tenant_id: str,
    app_ids: set[str],
    now: datetime,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> dict[str, timedelta]:
    """How long each app's run may go on before it counts as stuck; apps without history are left out.

    Read from the hourly table, every source of the app merged: a workflow is the same workflow
    whether a schedule or a person started it.
    """
    if not app_ids:
        return {}
    hists: dict[str, list[int]] = {}
    for subject_id, hist in session.execute(
        sa.select(OpsHourlyStat.subject_id, OpsHourlyStat.latency_hist).where(
            OpsHourlyStat.tenant_id == tenant_id,
            OpsHourlyStat.subject_type == OpsSubjectType.APP,
            OpsHourlyStat.subject_id.in_(app_ids),
            OpsHourlyStat.bucket_start >= now - _STUCK_BASELINE,
        )
    ).tuples():
        key = str(subject_id)
        hists[key] = histogram.merge([hists.get(key), hist])
    limits: dict[str, timedelta] = {}
    for app_id, hist in hists.items():
        p95 = histogram.percentile(hist, 0.95)
        if p95 is not None:
            limits[app_id] = max(
                timedelta(minutes=thresholds.stuck_minutes), timedelta(seconds=p95 * thresholds.stuck_factor)
            )
    return limits


def _human_input(session: Session, tenant_id: str, now: datetime) -> dict[str, Any]:
    rows = session.execute(
        sa.select(HumanInputForm.app_id, sa.func.count(), sa.func.min(HumanInputForm.created_at))
        .where(
            HumanInputForm.tenant_id == tenant_id,
            HumanInputForm.status == HumanInputFormStatus.WAITING,
            # A form past its expiry is waiting only until the timeout sweep gets to it.
            HumanInputForm.expiration_time > now,
        )
        .group_by(HumanInputForm.app_id)
    ).all()
    by_app = sorted(
        ({"app_id": str(app_id), "count": int(count), "oldest_at": _ts(oldest)} for app_id, count, oldest in rows),
        key=lambda item: item["oldest_at"] or 0,
    )
    oldest = min((oldest for _, _, oldest in rows if oldest), default=None)
    return {
        "waiting": sum(item["count"] for item in by_app),
        "oldest_at": _ts(oldest),
        "by_app": by_app[:_LIST_LIMIT],
    }


def _managed(session: Session, tenant_id: str, now: datetime) -> dict[str, Any]:
    running = session.scalar(
        sa.select(sa.func.count())
        .select_from(ManagedSession)
        .where(
            ManagedSession.tenant_id == tenant_id,
            ManagedSession.status.in_([ManagedSessionStatus.RUNNING, ManagedSessionStatus.RESCHEDULING]),
        )
    )
    queued_count, oldest_queued = session.execute(
        sa.select(sa.func.count(), sa.func.min(ManagedSessionTurn.created_at)).where(
            ManagedSessionTurn.tenant_id == tenant_id,
            ManagedSessionTurn.state == ManagedTurnState.QUEUED,
        )
    ).one()
    budget_rows = session.execute(
        sa.select(ManagedSession.id, ManagedSession.agent_id, ManagedSession.title, ManagedSession.updated_at)
        .where(
            ManagedSession.tenant_id == tenant_id,
            ManagedSession.stop_reason == ManagedSessionStopReason.BUDGET_REACHED,
            ManagedSession.updated_at >= now - _BUDGET_LOOKBACK,
        )
        .order_by(ManagedSession.updated_at.desc())
        .limit(_LIST_LIMIT)
    ).all()
    return {
        "running": int(running or 0),
        "queued_turns": int(queued_count or 0),
        "oldest_queued_at": _ts(oldest_queued),
        "budget_stopped": [
            {
                "session_id": str(row.id),
                "agent_id": str(row.agent_id),
                "title": row.title or "",
                "stopped_at": _ts(row.updated_at),
            }
            for row in budget_rows
        ],
    }


def queue_lengths() -> list[dict[str, Any]] | None:
    """Pending messages per watched queue, or ``None`` when the broker cannot be asked.

    Goes through the Celery app's own connection rather than opening one from
    ``CELERY_BROKER_URL``, so Sentinel and TLS brokers work the way they already do for the
    worker. Only a Redis broker exposes a list per queue; anything else answers ``None``.
    """
    queues = list(dict.fromkeys((*_WATCHED_QUEUES, dify_config.STAFFOS_MANAGED_TURN_QUEUE)))
    celery_app = current_app.extensions.get("celery")
    if celery_app is None:
        return None
    try:
        with celery_app.connection_for_read() as connection:
            client = connection.default_channel.client
            return [{"queue": name, "length": int(client.llen(name))} for name in queues]
    except Exception:
        logger.warning("staffos ops: could not read celery queue lengths", exc_info=True)
        return None


def snapshot(
    session: Session, tenant_id: str, now: datetime, thresholds: Thresholds = DEFAULT_THRESHOLDS
) -> dict[str, Any]:
    return {
        "workflows": _running(session, tenant_id, now, thresholds),
        "human_input": _human_input(session, tenant_id, now),
        "managed": _managed(session, tenant_id, now),
        "queues": queue_lengths(),
    }
