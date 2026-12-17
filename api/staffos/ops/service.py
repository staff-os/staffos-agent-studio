"""Read side of the operations overview: everything the page asks for, per workspace.

Workspace totals and per-subject numbers are read from different slices of the same table, and
that difference is the whole point of ``OpsSource``:

* **Totals** (``summary``, ``trends``) count top-level runs only -- an agent node inside a
  workflow is already part of that workflow's run.
* **Per subject** (``subjects``, alerts) counts everything a subject did, its calls from inside
  workflows included, because that is what its owner wants to see.

Debug runs are left out of both unless the caller asks for them.

Success rate is succeeded / (succeeded + failed). A run somebody stopped, or one waiting on a
human, did not fail, and counting it either way would move the number for reasons unrelated to
whether the agent works.

Every response is cached in Redis for a few seconds, keyed by everything that changes it. The page
polls every 30 s per open tab; the cache is what keeps ten admins with the page open from becoming
ten times the queries.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.orm import Session

from extensions.ext_mail import mail
from extensions.ext_redis import redis_client
from libs.datetime_utils import naive_utc_now
from models.account import Account, AccountStatus, TenantAccountJoin, TenantAccountRole
from models.agent import Agent, AgentScope, AgentStatus
from models.enums import AppStatus
from models.model import App, AppMode, Message
from models.workflow import WorkflowRun

from . import alert_store, histogram, live, probe
from . import alerts as alert_rules
from . import settings as ops_settings
from .models import DEFAULT_SOURCES, OpsHourlyStat, OpsModelHourlyStat, OpsModelSource, OpsSource
from .rollup import HOUR, epoch, floor_hour

logger = logging.getLogger(__name__)

_STATS_TTL = 30
_LIVE_TTL = 15
_USERS_TTL = 300
#: Distinct users are counted from the raw tables, which is only cheap enough over a week.
_ACTIVE_USERS_MAX_SPAN = timedelta(days=7)
_RECENT_SPAN = 2 * HOUR
_BASELINE_SPAN = timedelta(days=7)
#: Idle rows the subjects table receives. Anything that ran or is alerting is always listed.
_IDLE_SUBJECT_LIMIT = 1000
_TOTAL_SOURCES = frozenset({OpsSource.APP, OpsSource.TRIGGER, OpsSource.MANAGED})


class OpsRange(StrEnum):
    DAY = "24h"
    WEEK = "7d"
    MONTH = "30d"


_SPAN = {OpsRange.DAY: timedelta(hours=24), OpsRange.WEEK: timedelta(days=7), OpsRange.MONTH: timedelta(days=30)}


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    granularity: str

    @property
    def previous(self) -> Window:
        span = self.end - self.start
        return Window(self.start - span, self.start, self.granularity)


def window_for(range_: OpsRange, now: datetime) -> Window:
    """Whole hours, ending with the current one. The current hour is partial, and the rollup
    rewrites it every five minutes, so the latest point on a chart moves until the hour is over."""
    end = floor_hour(now) + HOUR
    return Window(end - _SPAN[range_], end, "hour" if range_ == OpsRange.DAY else "day")


@dataclass
class Totals:
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    stopped: int = 0
    paused: int = 0
    latency_sum: float = 0.0
    tokens: int = 0
    hist: list[int] | None = None

    def add(self, row: Any) -> None:
        self.runs += int(row.runs or 0)
        self.succeeded += int(row.succeeded or 0)
        self.failed += int(row.failed or 0)
        self.stopped += int(row.stopped or 0)
        self.paused += int(row.paused or 0)
        self.latency_sum += float(row.latency_sum or 0.0)
        self.tokens += int(row.total_tokens or 0)
        self.hist = histogram.merge([self.hist, row.latency_hist])

    def to_dict(self) -> dict[str, Any]:
        finished = self.succeeded + self.failed
        p95 = histogram.percentile(self.hist or histogram.empty(), 0.95)
        return {
            "runs": self.runs,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "stopped": self.stopped,
            "paused": self.paused,
            "success_rate": round(self.succeeded / finished, 4) if finished else None,
            "p95": round(p95, 2) if p95 is not None else None,
            "avg_latency": round(self.latency_sum / self.runs, 2) if self.runs else None,
            "tokens": self.tokens,
        }


def _cached[T](key: str, ttl: int, compute: Callable[[], T]) -> T:
    try:
        raw = redis_client.get(key)
        if raw:
            return json.loads(raw)
    except Exception:
        logger.warning("staffos ops cache read failed for %s", key, exc_info=True)
    value = compute()
    try:
        redis_client.setex(key, ttl, json.dumps(value))
    except Exception:
        logger.warning("staffos ops cache write failed for %s", key, exc_info=True)
    return value


def _sources(include_debugger: bool, base: Iterable[OpsSource]) -> list[str]:
    sources = {source.value for source in base}
    if include_debugger:
        sources.add(OpsSource.DEBUGGER.value)
    return sorted(sources)


def _rows(session: Session, tenant_id: str, start: datetime, end: datetime, sources: list[str]):
    return session.execute(
        sa.select(
            OpsHourlyStat.bucket_start,
            OpsHourlyStat.subject_type,
            OpsHourlyStat.subject_id,
            OpsHourlyStat.source,
            OpsHourlyStat.runs,
            OpsHourlyStat.succeeded,
            OpsHourlyStat.failed,
            OpsHourlyStat.stopped,
            OpsHourlyStat.paused,
            OpsHourlyStat.latency_sum,
            OpsHourlyStat.latency_hist,
            OpsHourlyStat.total_tokens,
        ).where(
            OpsHourlyStat.tenant_id == tenant_id,
            OpsHourlyStat.bucket_start >= start,
            OpsHourlyStat.bucket_start < end,
            OpsHourlyStat.source.in_(sources),
        )
    ).all()


def _zone(timezone: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(timezone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _bucket_keys(window: Window, zone: ZoneInfo) -> list[datetime]:
    """Every point a chart over ``window`` has, as naive UTC, so empty hours/days still plot."""
    keys: list[datetime] = []
    cursor = window.start
    while cursor < window.end:
        key = _bucket_key(cursor, window.granularity, zone)
        if not keys or keys[-1] != key:
            keys.append(key)
        cursor += HOUR
    return keys


def _bucket_key(bucket_start: datetime, granularity: str, zone: ZoneInfo) -> datetime:
    """The chart point an hour belongs to: itself, or the start of its local day in UTC."""
    if granularity == "hour":
        return bucket_start
    local = bucket_start.replace(tzinfo=UTC).astimezone(zone)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def catalog(session: Session, tenant_id: str) -> dict[tuple[str, str], dict[str, Any]]:
    """Every app and agent the console lists in this workspace, keyed like the stats rows.

    Agent runtime apps are left out -- their numbers are the agent's -- and so are knowledge
    pipelines. Workflow-local agents are left out because they have no page of their own; their
    runs still count towards the agent column of whatever they ran inside.
    """
    agents = session.execute(
        sa.select(
            Agent.id, Agent.name, Agent.app_id, Agent.backing_app_id, Agent.icon_type, Agent.icon, Agent.icon_background
        ).where(Agent.tenant_id == tenant_id, Agent.status == AgentStatus.ACTIVE, Agent.scope == AgentScope.ROSTER)
    ).all()
    runtime_apps = {
        str(app_id)
        for (app_id,) in session.execute(
            sa.select(sa.func.coalesce(Agent.backing_app_id, Agent.app_id)).where(Agent.tenant_id == tenant_id)
        )
        if app_id
    }

    items: dict[tuple[str, str], dict[str, Any]] = {}
    for row in session.execute(
        sa.select(App.id, App.name, App.mode, App.icon_type, App.icon, App.icon_background)
        .where(
            App.tenant_id == tenant_id,
            App.status == AppStatus.NORMAL,
            App.mode.not_in([AppMode.RAG_PIPELINE, AppMode.AGENT, AppMode.CHANNEL]),
        )
        .order_by(App.updated_at.desc())
    ):
        if str(row.id) in runtime_apps:
            continue
        items[("app", str(row.id))] = {
            "type": "app",
            "id": str(row.id),
            "name": row.name,
            "mode": str(row.mode),
            "icon_type": str(row.icon_type) if row.icon_type else None,
            "icon": row.icon,
            "icon_background": row.icon_background,
        }
    for row in agents:
        items[("agent", str(row.id))] = {
            "type": "agent",
            "id": str(row.id),
            "name": row.name,
            "mode": "agent",
            "icon_type": str(row.icon_type) if row.icon_type else None,
            "icon": row.icon,
            "icon_background": row.icon_background,
        }
    return items


def _subject_ref(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": item["type"], "id": item["id"], "name": item["name"], "mode": item["mode"]}


class OpsService:
    @staticmethod
    def summary(
        session: Session, *, tenant_id: str, range_: OpsRange, include_debugger: bool, now: datetime | None = None
    ) -> dict[str, Any]:
        now = now or naive_utc_now()
        window = window_for(range_, now)

        def compute() -> dict[str, Any]:
            total_sources = _sources(include_debugger, _TOTAL_SOURCES)
            subject_sources = _sources(include_debugger, DEFAULT_SOURCES)
            current, previous = Totals(), Totals()
            active: set[tuple[str, str]] = set()
            for row in _rows(session, tenant_id, window.previous.start, window.end, subject_sources):
                in_current = row.bucket_start >= window.start
                if row.source in total_sources:
                    (current if in_current else previous).add(row)
                if in_current and row.runs:
                    active.add((row.subject_type, row.subject_id))
            subjects = catalog(session, tenant_id)
            return {
                "range": range_.value,
                "current": {
                    **current.to_dict(),
                    "active_subjects": len(active & subjects.keys()),
                    "total_subjects": len(subjects),
                },
                "previous": previous.to_dict(),
            }

        key = f"staffos:ops:summary:{tenant_id}:{range_.value}:{int(include_debugger)}:{epoch(window.end)}"
        result = _cached(key, _STATS_TTL, compute)
        result["current"]["active_users"] = OpsService.active_users(
            session, tenant_id=tenant_id, start=window.start, end=window.end
        )
        return result

    @staticmethod
    def active_users(session: Session, *, tenant_id: str, start: datetime, end: datetime) -> int | None:
        """Distinct end users and console accounts that ran anything, or ``None`` past a week.

        Not in the hourly table: distinct counts do not add up across hours. Read from
        ``messages`` (through the workspace's apps, the only index it has) and ``workflow_runs``.
        """
        if end - start > _ACTIVE_USERS_MAX_SPAN:
            return None

        def compute() -> int:
            app_ids = sa.select(App.id).where(App.tenant_id == tenant_id).scalar_subquery()
            message_users = sa.select(sa.func.coalesce(Message.from_end_user_id, Message.from_account_id)).where(
                Message.app_id.in_(app_ids), Message.created_at >= start, Message.created_at < end
            )
            run_users = sa.select(WorkflowRun.created_by).where(
                WorkflowRun.tenant_id == tenant_id, WorkflowRun.created_at >= start, WorkflowRun.created_at < end
            )
            union = sa.union(message_users, run_users).subquery()
            return int(session.scalar(sa.select(sa.func.count()).select_from(union)) or 0)

        key = f"staffos:ops:users:{tenant_id}:{epoch(start)}:{epoch(end)}"
        return _cached(key, _USERS_TTL, compute)

    @staticmethod
    def trends(
        session: Session,
        *,
        tenant_id: str,
        range_: OpsRange,
        include_debugger: bool,
        timezone: str | None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = now or naive_utc_now()
        window = window_for(range_, now)
        zone = _zone(timezone)

        def compute() -> dict[str, Any]:
            points = {key: Totals() for key in _bucket_keys(window, zone)}
            for row in _rows(session, tenant_id, window.start, window.end, _sources(include_debugger, _TOTAL_SOURCES)):
                points.setdefault(_bucket_key(row.bucket_start, window.granularity, zone), Totals()).add(row)
            return {
                "range": range_.value,
                "granularity": window.granularity,
                "points": [{"t": epoch(key), **totals.to_dict()} for key, totals in sorted(points.items())],
            }

        key = f"staffos:ops:trends:{tenant_id}:{range_.value}:{int(include_debugger)}:{zone.key}:{epoch(window.end)}"
        return _cached(key, _STATS_TTL, compute)

    @staticmethod
    def subjects(
        session: Session,
        *,
        tenant_id: str,
        range_: OpsRange,
        include_debugger: bool,
        timezone: str | None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Every app and agent with its numbers over the range and a series for a sparkline.

        The whole workspace in one response, sorted, filtered and paged on the client, since the
        page sorts by four different columns. Idle rows are capped at ``_IDLE_SUBJECT_LIMIT``,
        most recently edited first, and ``idle_omitted`` says how many were left out; a row that
        ran or is alerting is never dropped.
        """
        now = now or naive_utc_now()
        window = window_for(range_, now)
        zone = _zone(timezone)

        def compute() -> dict[str, Any]:
            items = catalog(session, tenant_id)
            keys = _bucket_keys(window, zone)
            index = {key: position for position, key in enumerate(keys)}
            totals: dict[tuple[str, str], Totals] = {}
            series: dict[tuple[str, str], list[int]] = {}
            last_run: dict[tuple[str, str], datetime] = {}
            for row in _rows(session, tenant_id, window.start, window.end, _sources(include_debugger, DEFAULT_SOURCES)):
                subject = (row.subject_type, row.subject_id)
                if subject not in items:
                    continue
                totals.setdefault(subject, Totals()).add(row)
                position = index.get(_bucket_key(row.bucket_start, window.granularity, zone))
                if position is not None:
                    series.setdefault(subject, [0] * len(keys))[position] += int(row.runs or 0)
                if row.runs and (subject not in last_run or row.bucket_start > last_run[subject]):
                    last_run[subject] = row.bucket_start
            current = OpsService.alerts(session, tenant_id=tenant_id, now=now)
            # Silenced or not, a failing app is failing; the column says so either way.
            status = alert_rules.subject_status([*current["data"], *current["silenced"]])
            data = []
            idle = 0
            for subject, item in items.items():
                stats = totals.get(subject, Totals())
                worst = status.get(subject)
                if stats.runs == 0 and not worst:
                    idle += 1
                    if idle > _IDLE_SUBJECT_LIMIT:
                        continue
                data.append(
                    {
                        **item,
                        **stats.to_dict(),
                        "status": worst or ("idle" if stats.runs == 0 else "ok"),
                        "last_run_hour": epoch(last_run[subject]) if subject in last_run else None,
                        "series": series.get(subject, [0] * len(keys)),
                    }
                )
            return {
                "range": range_.value,
                "granularity": window.granularity,
                "data": data,
                "idle_omitted": max(idle - _IDLE_SUBJECT_LIMIT, 0),
            }

        key = f"staffos:ops:subjects:{tenant_id}:{range_.value}:{int(include_debugger)}:{zone.key}:{epoch(window.end)}"
        return _cached(key, _STATS_TTL, compute)

    @staticmethod
    def models(
        session: Session, *, tenant_id: str, range_: OpsRange, include_debugger: bool, now: datetime | None = None
    ) -> dict[str, Any]:
        """Calls, failures, tokens and latency per model over the range, busiest first.

        Calls whose model could not be read come back as one row with an empty provider and
        model, so the page can show how much is unattributed instead of silently dropping it.
        """
        now = now or naive_utc_now()
        window = window_for(range_, now)

        def compute() -> dict[str, Any]:
            sources = [OpsModelSource.RUN.value]
            if include_debugger:
                sources.append(OpsModelSource.DEBUGGER.value)
            grouped: dict[tuple[str, str], dict[str, Any]] = {}
            for row in session.execute(
                sa.select(
                    OpsModelHourlyStat.provider,
                    OpsModelHourlyStat.model,
                    OpsModelHourlyStat.calls,
                    OpsModelHourlyStat.failed,
                    OpsModelHourlyStat.latency_sum,
                    OpsModelHourlyStat.latency_hist,
                    OpsModelHourlyStat.total_tokens,
                ).where(
                    OpsModelHourlyStat.tenant_id == tenant_id,
                    OpsModelHourlyStat.bucket_start >= window.start,
                    OpsModelHourlyStat.bucket_start < window.end,
                    OpsModelHourlyStat.source.in_(sources),
                )
            ):
                item = grouped.setdefault(
                    (row.provider, row.model),
                    {"calls": 0, "failed": 0, "latency_sum": 0.0, "hist": None, "tokens": 0},
                )
                item["calls"] += int(row.calls or 0)
                item["failed"] += int(row.failed or 0)
                item["latency_sum"] += float(row.latency_sum or 0.0)
                item["hist"] = histogram.merge([item["hist"], row.latency_hist])
                item["tokens"] += int(row.total_tokens or 0)
            data = []
            for (provider, model), item in grouped.items():
                p95 = histogram.percentile(item["hist"] or histogram.empty(), 0.95)
                calls = item["calls"]
                data.append(
                    {
                        "provider": provider,
                        "model": model,
                        "calls": calls,
                        "failed": item["failed"],
                        "failure_rate": round(item["failed"] / calls, 4) if calls else None,
                        "tokens": item["tokens"],
                        "p95": round(p95, 2) if p95 is not None else None,
                        "avg_latency": round(item["latency_sum"] / calls, 2) if calls else None,
                    }
                )
            data.sort(key=lambda item: (-item["calls"], item["provider"], item["model"]))
            return {"range": range_.value, "data": data}

        key = f"staffos:ops:models:{tenant_id}:{range_.value}:{int(include_debugger)}:{epoch(window.end)}"
        return _cached(key, _STATS_TTL, compute)

    @staticmethod
    def live(session: Session, *, tenant_id: str, now: datetime | None = None) -> dict[str, Any]:
        now = now or naive_utc_now()

        def compute() -> dict[str, Any]:
            thresholds, _ = ops_settings.load(session, tenant_id)
            snapshot = live.snapshot(session, tenant_id, now, thresholds)
            items = catalog(session, tenant_id)
            # Names for the rows the page lists, so it does not have to look each one up.
            for run in snapshot["workflows"]["stuck"]:
                run["subject"] = _named(items, "app", run["app_id"])
            for form in snapshot["human_input"]["by_app"]:
                form["subject"] = _named(items, "app", form["app_id"])
            for stopped in snapshot["managed"]["budget_stopped"]:
                stopped["subject"] = _named(items, "agent", stopped["agent_id"])
            return {**snapshot, "generated_at": epoch(now)}

        return _cached(f"staffos:ops:live:{tenant_id}", _LIVE_TTL, compute)

    @staticmethod
    def health(now: datetime | None = None) -> dict[str, Any]:
        """Not per workspace: every workspace on a deployment shares the same components."""
        now = now or naive_utc_now()
        return _cached(
            "staffos:ops:health",
            _LIVE_TTL,
            lambda: {"components": probe.probe_all(now), "generated_at": epoch(now)},
        )

    @staticmethod
    def evaluate_alerts(session: Session, *, tenant_id: str, now: datetime) -> list[dict[str, Any]]:
        """Every condition that holds right now, with its fingerprint. Not cached, not stored:
        the page reads it through ``alerts``, the beat task through ``staffos.ops.tasks``."""
        thresholds, _ = ops_settings.load(session, tenant_id)
        items = catalog(session, tenant_id)
        refs = {key: _subject_ref(item) for key, item in items.items()}
        end = floor_hour(now) + HOUR
        recent: dict[tuple[str, str], dict[str, Any]] = {}
        baseline: dict[tuple[str, str], dict[str, Any]] = {}
        for row in _rows(session, tenant_id, end - _BASELINE_SPAN, end, _sources(False, DEFAULT_SOURCES)):
            key = (row.subject_type, row.subject_id)
            targets = [baseline]
            if row.bucket_start >= end - _RECENT_SPAN:
                targets.append(recent)
            for target in targets:
                stats = target.setdefault(key, {"runs": 0, "failed": 0, "hist": histogram.empty()})
                stats["runs"] += int(row.runs or 0)
                stats["failed"] += int(row.failed or 0)
                stats["hist"] = histogram.merge([stats["hist"], row.latency_hist])
        snapshot = OpsService.live(session, tenant_id=tenant_id, now=now)
        components = OpsService.health(now)["components"]
        return alert_rules.ordered(
            [
                *alert_rules.subject_alerts(recent, baseline, refs, thresholds),
                *alert_rules.live_alerts(snapshot, refs, epoch(now), thresholds),
                *alert_rules.health_alerts(components),
            ]
        )

    @staticmethod
    def alerts(session: Session, *, tenant_id: str, now: datetime | None = None) -> dict[str, Any]:
        """Current alerts with what the store knows about each; silenced ones listed apart."""
        now = now or naive_utc_now()

        def compute() -> dict[str, Any]:
            found = OpsService.evaluate_alerts(session, tenant_id=tenant_id, now=now)
            active, silenced = alert_store.annotate(session, tenant_id, found, now)
            return {"data": active, "silenced": silenced, "generated_at": epoch(now)}

        return _cached(_alerts_key(tenant_id), _LIVE_TTL, compute)

    @staticmethod
    def alert_history(session: Session, *, tenant_id: str, now: datetime | None = None) -> dict[str, Any]:
        now = now or naive_utc_now()
        return {"data": alert_store.history(session, tenant_id, now), "generated_at": epoch(now)}

    @staticmethod
    def act_on_alert(
        session: Session,
        *,
        tenant_id: str,
        account_id: str,
        fingerprint: str,
        action: str,
        minutes: int | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Acknowledge, silence or unsilence. ``False`` when the alert has already cleared --
        except unsilencing, which also lifts a silence waiting for the next occurrence."""
        now = now or naive_utc_now()
        if action == "unsilence":
            alert_store.unsilence(session, tenant_id, fingerprint, now)
            forget_cached(tenant_id)
            return True
        current = next(
            (
                alert
                for alert in OpsService.evaluate_alerts(session, tenant_id=tenant_id, now=now)
                if alert["fingerprint"] == fingerprint
            ),
            None,
        )
        if current is None:
            return False
        row = alert_store.ensure_open(session, tenant_id, current, now)
        if action == "acknowledge":
            alert_store.acknowledge(row, account_id, now)
        elif action == "silence":
            alert_store.silence(row, account_id, int(minutes or 0), now)
        else:
            raise ValueError(f"unknown alert action {action!r}")
        forget_cached(tenant_id)
        return True

    @staticmethod
    def settings(session: Session, *, tenant_id: str) -> dict[str, Any]:
        thresholds, notification = ops_settings.load(session, tenant_id)
        return {
            "thresholds": thresholds.model_dump(),
            "defaults": ops_settings.DEFAULT_THRESHOLDS.model_dump(),
            "notification": notification.model_dump(),
            "mail_ready": _mail_ready(),
            "admins": _admins(session, tenant_id),
        }

    @staticmethod
    def update_settings(
        session: Session,
        *,
        tenant_id: str,
        account_id: str,
        thresholds: ops_settings.Thresholds,
        notification: ops_settings.Notification,
    ) -> dict[str, Any]:
        if notification.recipients is not None:
            allowed = {admin["id"] for admin in _admins(session, tenant_id)}
            notification = notification.model_copy(
                update={"recipients": [account for account in notification.recipients if account in allowed]}
            )
        ops_settings.save(session, tenant_id, thresholds=thresholds, notification=notification, account_id=account_id)
        session.flush()
        forget_cached(tenant_id)
        return OpsService.settings(session, tenant_id=tenant_id)


def _alerts_key(tenant_id: str) -> str:
    return f"staffos:ops:alerts:{tenant_id}"


def forget_cached(tenant_id: str) -> None:
    """Drop the cached answers an action or a settings change makes stale."""
    try:
        redis_client.delete(_alerts_key(tenant_id), f"staffos:ops:live:{tenant_id}")
    except Exception:
        logger.warning("staffos ops cache delete failed for %s", tenant_id, exc_info=True)


def _mail_ready() -> bool:
    return mail.is_inited()


def _admins(session: Session, tenant_id: str) -> list[dict[str, str]]:
    """Who can be mailed: the workspace's owners and admins."""
    rows = session.execute(
        sa.select(Account.id, Account.name, Account.email)
        .join(TenantAccountJoin, TenantAccountJoin.account_id == Account.id)
        .where(
            TenantAccountJoin.tenant_id == tenant_id,
            TenantAccountJoin.role.in_([TenantAccountRole.OWNER, TenantAccountRole.ADMIN]),
            Account.status == AccountStatus.ACTIVE,
        )
        .order_by(Account.name)
    ).all()
    return [{"id": str(row.id), "name": row.name, "email": row.email} for row in rows]


def _named(items: dict[tuple[str, str], dict[str, Any]], kind: str, subject_id: str) -> dict[str, Any] | None:
    item = items.get((kind, subject_id))
    return _subject_ref(item) if item else None
