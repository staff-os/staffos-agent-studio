"""Celery tasks behind the operations overview: the hourly rollup and the alert evaluation.

Three rollup entry points, all of them "recompute these hours", differing only in which hours:

``rollup_recent_ops_stats_task``
    Beat, every five minutes: the previous hour and the current one. Also writes the heartbeat
    the health panel reads to tell whether beat and the worker are alive, and on its first run in
    a deployment queues the 30-day backfill, so a fresh install has history without anyone running
    a command.

``rollup_previous_day_ops_stats_task``
    Beat, nightly: the whole previous UTC day. Catches runs that finished more than two hours
    after they started, and anything the five-minute task missed while the worker was down.

``backfill_ops_stats_task``
    Queued by the above, or by hand: the last N days.

Each hour is its own transaction, so a backfill holds no lock for long and a failure loses one
hour, not the batch. A Redis lock per task keeps a slow run from piling up behind the next tick
of the same task. The three tasks lock separately, so the nightly run is never skipped because
the five-minute one happened to be working; where their hours overlap, the later write wins and
an hour that loses on the unique key is simply recomputed by the next pass.

And one for alerts, ``sync_ops_alerts_task``: beat, every two minutes, evaluates the rules for each
active workspace, records what started and what cleared (``staffos.ops.alert_store``) and mails
what is new (``staffos.ops.notify``). It runs whether or not anybody has the page open -- that is
the point of having it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from celery import shared_task
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from libs.datetime_utils import naive_utc_now
from models.account import Tenant
from models.workflow import WorkflowRun

from . import alert_store, notify
from . import settings as ops_settings
from .models import OpsAlert, OpsHourlyStat
from .rollup import HOUR, floor_hour, hours_between, rollup_hour

logger = logging.getLogger(__name__)

#: A queue every self-hosted worker consumes, the one resource migration uses too.
OPS_QUEUE = "dataset"

HEARTBEAT_KEY = "staffos:ops:rollup:heartbeat"
_BACKFILL_MARKER_KEY = "staffos:ops:rollup:backfilled"
_LOCK_PREFIX = "staffos:ops:rollup:lock:"
BACKFILL_DAYS = 30


def rollup_hours(hours: list) -> int:
    written = 0
    for hour in hours:
        try:
            with session_factory.create_session() as session:
                written += rollup_hour(session, hour)
                session.commit()
        except Exception:
            # One bad hour must not stop the rest of a backfill; the next pass retries it.
            logger.exception("staffos ops rollup failed for hour %s", hour)
    return written


def _locked(name: str, run, *, timeout: int):
    lock = redis_client.lock(_LOCK_PREFIX + name, timeout=timeout, thread_local=False)
    if not lock.acquire(blocking=False):
        logger.info("staffos ops rollup %s skipped: the previous run is still working", name)
        return None
    try:
        return run()
    finally:
        try:
            lock.release()
        except Exception:
            # Expired while we worked; the next run takes it over.
            logger.warning("staffos ops rollup lock expired before release")


@shared_task(queue=OPS_QUEUE, ignore_result=True)
def rollup_recent_ops_stats_task() -> None:
    now = naive_utc_now()
    current = floor_hour(now)
    written = _locked("recent", lambda: rollup_hours([current - HOUR, current]), timeout=300)
    if written is None:
        return

    redis_client.set(HEARTBEAT_KEY, now.isoformat())
    # SET NX doubles as "has this deployment ever been backfilled". Losing Redis re-runs the
    # backfill, which is harmless: every hour is recomputed, not appended.
    if redis_client.set(_BACKFILL_MARKER_KEY, now.isoformat(), nx=True):
        backfill_ops_stats_task.apply_async(kwargs={"days": BACKFILL_DAYS}, queue=OPS_QUEUE)


@shared_task(queue=OPS_QUEUE, ignore_result=True)
def rollup_previous_day_ops_stats_task() -> None:
    today = floor_hour(naive_utc_now()).replace(hour=0)
    _locked("day", lambda: rollup_hours(hours_between(today - timedelta(days=1), today)), timeout=1800)


@shared_task(queue=OPS_QUEUE, ignore_result=True)
def backfill_ops_stats_task(days: int = BACKFILL_DAYS) -> None:
    days = max(1, min(int(days), 400))
    # Up to the start of the previous hour; the five-minute task owns the two most recent.
    end = floor_hour(naive_utc_now()) - HOUR
    hours = hours_between(end - timedelta(days=days), end)
    written = _locked("backfill", lambda: rollup_hours(hours), timeout=3600)
    logger.info("staffos ops backfill: %s hours, %s rows", len(hours), written)


#: Workspaces whose alerts are evaluated: any with runs in the last week, any with a run in
#: progress, any with an alert still open (so it can clear). A workspace nobody uses raises nothing
#: worth evaluating every two minutes.
_ACTIVE_SPAN = timedelta(days=7)


def _active_tenants(session: Session, now: datetime) -> list[str]:
    tenants: set[str] = set()
    for query in (
        select(OpsHourlyStat.tenant_id).where(OpsHourlyStat.bucket_start >= now - _ACTIVE_SPAN).distinct(),
        select(OpsAlert.tenant_id).where(OpsAlert.resolved_at.is_(None)).distinct(),
        select(WorkflowRun.tenant_id)
        .where(WorkflowRun.status == "running", WorkflowRun.created_at >= now - timedelta(hours=48))
        .distinct(),
    ):
        tenants.update(str(tenant_id) for tenant_id in session.scalars(query))
    return sorted(tenants)


def sync_tenant_alerts(tenant_id: str, now: datetime) -> int:
    """Evaluate one workspace, record what changed, mail what is new. Returns emails sent."""
    # Not at the top: the service reads the probes, and the probes read this module's heartbeat key.
    from .service import OpsService, forget_cached

    with session_factory.create_session() as session:
        found = OpsService.evaluate_alerts(session, tenant_id=tenant_id, now=now)
        opened = alert_store.sync(session, tenant_id, found, now)
        _, notification = ops_settings.load(session, tenant_id)
        workspace = session.get(Tenant, tenant_id)
        sent = notify.send(
            session,
            tenant_id=tenant_id,
            workspace=workspace.name if workspace else tenant_id,
            rows=opened,
            notification=notification,
            now=now,
        )
        session.commit()
    forget_cached(tenant_id)
    return sent


@shared_task(queue=OPS_QUEUE, ignore_result=True)
def sync_ops_alerts_task() -> None:
    """Beat, every two minutes: evaluate the alert rules for every active workspace."""

    def run() -> int:
        now = naive_utc_now()
        with session_factory.create_session() as session:
            tenants = _active_tenants(session, now)
        sent = 0
        for tenant_id in tenants:
            try:
                sent += sync_tenant_alerts(tenant_id, now)
            except Exception:
                # One workspace's bad data must not keep the others from being evaluated.
                logger.exception("staffos ops alert sync failed for %s", tenant_id)
        return sent

    _locked("alerts", run, timeout=110)
