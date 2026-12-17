"""Fold the run sources into ``staffos_ops_hourly_stats``, one hour at a time.

Every call recomputes whole hours from scratch: delete the hour's rows for every workspace, read
the hour from the sources, write it again. That makes it idempotent -- a beat tick that overlaps
the previous one, a nightly re-run, a manual backfill all converge on the same rows -- and it is
what corrects an hour after the fact: a workflow still running when its hour was first rolled up
is counted the next time the hour is recomputed, once it has finished. The beat task recomputes
the last two hours every five minutes and the nightly task the whole previous day, so a run is
missing from the page for at most the length of the run plus five minutes, or until the next
night for a run longer than two hours.

## What counts, and as whose

Four sources, folded into one set of counters. The rules that keep the workspace totals from
counting the same work twice:

* **A chatflow is counted once, by its message.** An advanced-chat app writes both a message and
  a ``type=chat`` workflow run per turn; the workflow run is skipped. Same rule the agent
  monitoring page applies (``services/agent/observability_service.py``).
* **An agent node inside a workflow belongs to the agent, not to the totals.** The workflow run
  around it is already counted against the workflow app, so these rows carry
  ``OpsSource.WORKFLOW``, which the read side keeps out of every workspace-wide number.
* **Messages of an agent's runtime app belong to the agent.** The runtime app is an
  implementation detail (``Agent.backing_app_id``, or ``app_id`` for app-backed agents) that the
  console never lists as an app of its own.
* **Knowledge pipeline runs are not agent work** and are skipped entirely.
* **Evaluation runs are not traffic.** Upstream's Evaluation runs a workflow-type app under test
  as a service-API call; such a run is recognised by the ``evaluation_run_items`` row pointing at
  it (``workflow_run_id``, indexed) and skipped, with the agent nodes inside it. An Agent under
  evaluation runs on the agent backend directly and leaves no message, so nothing reaches here.
  A customised evaluator workflow's own runs are not marked by upstream and are still counted.

Runs still in progress (``running``, ``scheduled``, a ``queued`` or ``claimed`` turn) are not
counted here; the live snapshot (``staffos.ops.live``) is what reports them.

Every query is plain SQLAlchemy Core over columns that exist on every supported database, and the
grouping happens in Python. An hour of messages is small enough to stream, and the alternative --
truncating timestamps to the hour in SQL -- is spelled differently on each dialect.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.agent import APP_BACKED_AGENT_SOURCES, Agent, WorkflowAgentNodeBinding
from models.enums import MessageStatus, WorkflowRunTriggeredFrom
from models.evaluation import EvaluationRunItem
from models.model import App, AppMode, Message
from models.workflow import WorkflowNodeExecutionModel, WorkflowRun, WorkflowType
from staffos.managed.models import ManagedSession, ManagedSessionTurn, ManagedTurnState

from . import histogram
from .model_usage import metadata_tokens, rollup_model_hour
from .models import OpsHourlyStat, OpsSource, OpsSubjectType

logger = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
_STREAM_BATCH = 2000

SUCCEEDED = "succeeded"
FAILED = "failed"
STOPPED = "stopped"
PAUSED = "paused"

_INVOKE_FROM_SOURCE = {
    "debugger": OpsSource.DEBUGGER,
    "trigger": OpsSource.TRIGGER,
}

_TRIGGERED_FROM_SOURCE = {
    WorkflowRunTriggeredFrom.APP_RUN: OpsSource.APP,
    WorkflowRunTriggeredFrom.DEBUGGING: OpsSource.DEBUGGER,
    WorkflowRunTriggeredFrom.WEBHOOK: OpsSource.TRIGGER,
    WorkflowRunTriggeredFrom.SCHEDULE: OpsSource.TRIGGER,
    WorkflowRunTriggeredFrom.PLUGIN: OpsSource.TRIGGER,
}

_WORKFLOW_RUN_OUTCOME = {
    "succeeded": SUCCEEDED,
    "partial-succeeded": SUCCEEDED,
    "failed": FAILED,
    "stopped": STOPPED,
    "paused": PAUSED,
}

_NODE_OUTCOME = {
    "succeeded": SUCCEEDED,
    "failed": FAILED,
    "exception": FAILED,
    "stopped": STOPPED,
    "paused": PAUSED,
}


def floor_hour(value: datetime) -> datetime:
    return value.replace(minute=0, second=0, microsecond=0)


def epoch(value: datetime) -> int:
    """Epoch seconds of a naive UTC timestamp.

    Not ``libs.helper.to_timestamp``: that calls ``datetime.timestamp()`` on the naive value,
    which reads it as *server-local* time. Upstream gets away with it because its containers run
    in UTC; the day buckets here are computed in UTC explicitly and have to come out the same on a
    host that is not.
    """
    return int(value.replace(tzinfo=UTC).timestamp())


@dataclass(frozen=True)
class Fact:
    """One finished run, already attributed. What every source is folded into."""

    tenant_id: str
    created_at: datetime
    subject_type: OpsSubjectType
    subject_id: str
    source: OpsSource
    outcome: str
    latency: float
    tokens: int


@dataclass
class _Counters:
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    stopped: int = 0
    paused: int = 0
    latency_sum: float = 0.0
    hist: list[int] = field(default_factory=histogram.empty)
    total_tokens: int = 0

    def add(self, fact: Fact) -> None:
        self.runs += 1
        if fact.outcome == SUCCEEDED:
            self.succeeded += 1
        elif fact.outcome == FAILED:
            self.failed += 1
        elif fact.outcome == STOPPED:
            self.stopped += 1
        elif fact.outcome == PAUSED:
            self.paused += 1
        latency = max(float(fact.latency or 0.0), 0.0)
        self.latency_sum += latency
        histogram.add(self.hist, latency)
        self.total_tokens += max(int(fact.tokens or 0), 0)


_Key = tuple[str, datetime, str, str, str]


def aggregate(facts: Iterable[Fact]) -> dict[_Key, _Counters]:
    rows: dict[_Key, _Counters] = {}
    for fact in facts:
        key = (fact.tenant_id, floor_hour(fact.created_at), fact.subject_type.value, fact.subject_id, fact.source.value)
        rows.setdefault(key, _Counters()).add(fact)
    return rows


class _AppIndex:
    """Which workspace and which subject each app id stands for, loaded once per hour."""

    def __init__(self, session: Session, app_ids: set[str]):
        self.tenant_of: dict[str, str] = {}
        self.mode_of: dict[str, str] = {}
        self.agent_of: dict[str, str] = {}
        if not app_ids:
            return

        ids = sorted(app_ids)
        for app_id, tenant_id, mode in session.execute(
            sa.select(App.id, App.tenant_id, App.mode).where(App.id.in_(ids))
        ):
            self.tenant_of[str(app_id)] = str(tenant_id)
            self.mode_of[str(app_id)] = str(mode)

        for agent_id, app_id, backing_app_id, source in session.execute(
            sa.select(Agent.id, Agent.app_id, Agent.backing_app_id, Agent.source).where(
                sa.or_(Agent.backing_app_id.in_(ids), Agent.app_id.in_(ids))
            )
        ):
            if backing_app_id:
                self.agent_of[str(backing_app_id)] = str(agent_id)
            elif app_id and source in APP_BACKED_AGENT_SOURCES:
                # Without a backing app, ``app_id`` is the agent's own app only for app-backed
                # agents. A workflow-only agent's ``app_id`` is the workflow it sits in.
                self.agent_of.setdefault(str(app_id), str(agent_id))

    def subject(self, app_id: str) -> tuple[OpsSubjectType, str]:
        agent_id = self.agent_of.get(app_id)
        if agent_id:
            return OpsSubjectType.AGENT, agent_id
        return OpsSubjectType.APP, app_id


def _message_facts(session: Session, start: datetime, end: datetime) -> Iterator[Fact]:
    stmt = (
        sa.select(
            Message.app_id,
            Message.created_at,
            Message.status,
            Message.error,
            Message.invoke_from,
            Message.provider_response_latency,
            Message.message_tokens,
            Message.answer_tokens,
        )
        .where(Message.created_at >= start, Message.created_at < end)
        .execution_options(yield_per=_STREAM_BATCH)
    )
    rows = session.execute(stmt).all()
    apps = _AppIndex(session, {str(row.app_id) for row in rows})
    for row in rows:
        app_id = str(row.app_id)
        tenant_id = apps.tenant_of.get(app_id)
        if tenant_id is None or apps.mode_of.get(app_id) == AppMode.RAG_PIPELINE:
            continue
        status = str(row.status or MessageStatus.NORMAL)
        if row.error or status == MessageStatus.ERROR:
            outcome = FAILED
        elif status == MessageStatus.PAUSED:
            outcome = PAUSED
        else:
            outcome = SUCCEEDED
        subject_type, subject_id = apps.subject(app_id)
        yield Fact(
            tenant_id=tenant_id,
            created_at=row.created_at,
            subject_type=subject_type,
            subject_id=subject_id,
            source=_INVOKE_FROM_SOURCE.get(str(row.invoke_from or ""), OpsSource.APP),
            outcome=outcome,
            latency=float(row.provider_response_latency or 0.0),
            tokens=int(row.message_tokens or 0) + int(row.answer_tokens or 0),
        )


def _workflow_run_facts(session: Session, start: datetime, end: datetime) -> Iterator[Fact]:
    stmt = (
        sa.select(
            WorkflowRun.tenant_id,
            WorkflowRun.app_id,
            WorkflowRun.triggered_from,
            WorkflowRun.status,
            WorkflowRun.elapsed_time,
            WorkflowRun.total_tokens,
            WorkflowRun.created_at,
        )
        .where(
            WorkflowRun.created_at >= start,
            WorkflowRun.created_at < end,
            # Chatflow turns are counted by their message; see the module docstring.
            WorkflowRun.type != WorkflowType.CHAT,
            # Evaluation traffic is not business traffic; see the module docstring.
            ~sa.exists().where(EvaluationRunItem.workflow_run_id == WorkflowRun.id),
        )
        .execution_options(yield_per=_STREAM_BATCH)
    )
    for row in session.execute(stmt):
        source = _TRIGGERED_FROM_SOURCE.get(row.triggered_from)
        outcome = _WORKFLOW_RUN_OUTCOME.get(str(row.status))
        if source is None or outcome is None:
            continue
        yield Fact(
            tenant_id=str(row.tenant_id),
            created_at=row.created_at,
            subject_type=OpsSubjectType.APP,
            subject_id=str(row.app_id),
            source=source,
            outcome=outcome,
            latency=float(row.elapsed_time or 0.0),
            tokens=int(row.total_tokens or 0),
        )


def _agent_node_facts(session: Session, start: datetime, end: datetime) -> Iterator[Fact]:
    """Agent nodes inside workflow runs, attributed to the agent bound to that node version.

    Driven from ``workflow_runs`` by creation time (indexed), then down to the node executions of
    the run through ``workflow_run_id`` (indexed). The binding has to match the run's workflow
    *version*: the same node id can be bound to different agents in different versions.
    """
    wr = WorkflowRun.__table__
    wne = WorkflowNodeExecutionModel.__table__
    binding = WorkflowAgentNodeBinding.__table__
    stmt = (
        sa.select(
            wr.c.tenant_id,
            wr.c.created_at,
            wr.c.triggered_from,
            binding.c.agent_id,
            wne.c.status,
            wne.c.elapsed_time,
            wne.c.execution_metadata,
        )
        .select_from(wr)
        .join(
            binding,
            sa.and_(
                binding.c.tenant_id == wr.c.tenant_id,
                binding.c.app_id == wr.c.app_id,
                binding.c.workflow_id == wr.c.workflow_id,
                binding.c.workflow_version == wr.c.version,
                binding.c.agent_id.is_not(None),
            ),
        )
        .join(wne, sa.and_(wne.c.workflow_run_id == wr.c.id, wne.c.node_id == binding.c.node_id))
        .where(
            wr.c.created_at >= start,
            wr.c.created_at < end,
            ~sa.exists().where(EvaluationRunItem.workflow_run_id == wr.c.id),
        )
        .execution_options(yield_per=_STREAM_BATCH)
    )
    for row in session.execute(stmt):
        outcome = _NODE_OUTCOME.get(str(row.status))
        if outcome is None:
            continue
        triggered_from = str(row.triggered_from)
        source = (
            OpsSource.DEBUGGER
            if triggered_from in (WorkflowRunTriggeredFrom.DEBUGGING, WorkflowRunTriggeredFrom.RAG_PIPELINE_DEBUGGING)
            else OpsSource.WORKFLOW
        )
        yield Fact(
            tenant_id=str(row.tenant_id),
            created_at=row.created_at,
            subject_type=OpsSubjectType.AGENT,
            subject_id=str(row.agent_id),
            source=source,
            outcome=outcome,
            latency=float(row.elapsed_time or 0.0),
            tokens=metadata_tokens(row.execution_metadata),
        )


def _managed_turn_facts(session: Session, start: datetime, end: datetime) -> Iterator[Fact]:
    """Finished Managed Agents turns, attributed to the session's agent.

    A turn carries no token count of its own -- usage accumulates on the session -- so these rows
    count runs and latency only. Latency is queue-to-finish, the wait included, because that is
    what the caller experienced.
    """
    stmt = (
        sa.select(
            ManagedSessionTurn.tenant_id,
            ManagedSessionTurn.state,
            ManagedSessionTurn.created_at,
            ManagedSessionTurn.updated_at,
            ManagedSession.agent_id,
        )
        .join(ManagedSession, ManagedSession.id == ManagedSessionTurn.session_id)
        .where(
            ManagedSessionTurn.created_at >= start,
            ManagedSessionTurn.created_at < end,
            ManagedSessionTurn.state.in_([ManagedTurnState.DONE, ManagedTurnState.FAILED]),
        )
    )
    for row in session.execute(stmt):
        latency = (row.updated_at - row.created_at).total_seconds() if row.updated_at and row.created_at else 0.0
        yield Fact(
            tenant_id=str(row.tenant_id),
            created_at=row.created_at,
            subject_type=OpsSubjectType.AGENT,
            subject_id=str(row.agent_id),
            source=OpsSource.MANAGED,
            outcome=SUCCEEDED if row.state == ManagedTurnState.DONE else FAILED,
            latency=latency,
            tokens=0,
        )


def collect(session: Session, start: datetime, end: datetime) -> Iterator[Fact]:
    yield from _message_facts(session, start, end)
    yield from _workflow_run_facts(session, start, end)
    yield from _agent_node_facts(session, start, end)
    yield from _managed_turn_facts(session, start, end)


def rollup_hour(session: Session, hour: datetime) -> int:
    """Recompute one hour for every workspace. Returns the number of rows written.

    The caller owns the transaction: the delete and the inserts have to land together, or a
    reader in between sees the hour empty.
    """
    start = floor_hour(hour)
    end = start + HOUR
    rows = aggregate(collect(session, start, end))

    session.execute(
        sa.delete(OpsHourlyStat).where(OpsHourlyStat.bucket_start >= start, OpsHourlyStat.bucket_start < end)
    )
    if rows:
        session.execute(
            sa.insert(OpsHourlyStat),
            [
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "bucket_start": bucket_start,
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "source": source,
                    "runs": counters.runs,
                    "succeeded": counters.succeeded,
                    "failed": counters.failed,
                    "stopped": counters.stopped,
                    "paused": counters.paused,
                    "latency_sum": counters.latency_sum,
                    "latency_hist": counters.hist,
                    "total_tokens": counters.total_tokens,
                }
                for (tenant_id, bucket_start, subject_type, subject_id, source), counters in rows.items()
            ],
        )
    rollup_model_hour(session, start, end)
    return len(rows)


def hours_between(start: datetime, end: datetime) -> list[datetime]:
    hours: list[datetime] = []
    cursor = floor_hour(start)
    while cursor < end:
        hours.append(cursor)
        cursor += HOUR
    return hours
