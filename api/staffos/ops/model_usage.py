"""Calls per model per hour, for the model panel of the operations overview.

Where a model call is recorded, and how its model is found:

* **Messages** of chat, completion and agent apps carry ``model_provider`` and ``model_id``.
  Chatflow messages carry neither -- their model calls are the LLM nodes below -- so nothing is
  counted twice.
* **LLM-type workflow nodes** (``llm``, ``question-classifier``, ``parameter-extractor``) write the
  model into ``process_data``. Workflow runs of every type are read, chatflow turns included.
* **Agent nodes** do not name their model; they name the agent configuration snapshot they ran
  (``process_data.agent_config_snapshot_id``), and the snapshot names the model.

Not counted: Managed Agents turns, which carry no per-turn usage, and knowledge-pipeline runs.
A node whose model cannot be read (offloaded ``process_data``, a deleted snapshot) is counted
under an empty provider and model, so the totals still add up and the page can say how much of
it is unattributed.

Derived like the subject table: ``rollup_model_hour`` deletes the hour and writes it again, in the
same transaction as ``staffos.ops.rollup.rollup_hour``, which calls it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.agent import AgentConfigSnapshot
from models.enums import MessageStatus, WorkflowRunTriggeredFrom
from models.model import App, AppMode, Message
from models.workflow import WorkflowNodeExecutionModel, WorkflowRun

from . import histogram
from .models import OpsModelHourlyStat, OpsModelSource

_LLM_NODE_TYPES = ("llm", "question-classifier", "parameter-extractor")
_AGENT_NODE_TYPE = "agent"
_FAILED_NODE = frozenset({"failed", "exception"})
_FINISHED_NODE = frozenset({"succeeded", "failed", "exception", "stopped"})
_DEBUG_TRIGGERS = frozenset({WorkflowRunTriggeredFrom.DEBUGGING})
_PIPELINE_TRIGGERS = (WorkflowRunTriggeredFrom.RAG_PIPELINE_RUN, WorkflowRunTriggeredFrom.RAG_PIPELINE_DEBUGGING)
_STREAM_BATCH = 2000
# ``process_data`` past the offload limit is stored truncated; the two keys may still be legible.
_PROVIDER_RE = re.compile(r'"model_provider"\s*:\s*"([^"]+)"')
_NAME_RE = re.compile(r'"model_name"\s*:\s*"([^"]+)"')


@dataclass(frozen=True)
class Call:
    tenant_id: str
    created_at: datetime
    provider: str
    model: str
    source: OpsModelSource
    failed: bool
    latency: float
    tokens: int


@dataclass
class _Counters:
    calls: int = 0
    failed: int = 0
    latency_sum: float = 0.0
    hist: list[int] = field(default_factory=histogram.empty)
    total_tokens: int = 0

    def add(self, call: Call) -> None:
        self.calls += 1
        self.failed += int(call.failed)
        latency = max(float(call.latency or 0.0), 0.0)
        self.latency_sum += latency
        histogram.add(self.hist, latency)
        self.total_tokens += max(int(call.tokens or 0), 0)


def _json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _llm_model(raw: str | None) -> tuple[str, str]:
    data = _json(raw)
    provider, name = data.get("model_provider"), data.get("model_name")
    if not (provider and name) and raw:
        provider_match, name_match = _PROVIDER_RE.search(raw), _NAME_RE.search(raw)
        provider = provider or (provider_match.group(1) if provider_match else None)
        name = name or (name_match.group(1) if name_match else None)
    return str(provider or ""), str(name or "")


def metadata_tokens(raw: str | None) -> int:
    """Token usage of a node execution, from wherever that node version put it.

    LLM nodes and agent nodes write ``total_tokens`` at the top level; agent executions that went
    through the Agent backend carry it nested under the agent log instead. Same two paths, same order, as the
    statistics query in ``services/agent/observability_service.py``.
    """
    if not raw:
        return 0
    try:
        data: Any = json.loads(raw)
    except (TypeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    value = data.get("total_tokens")
    if value is None:
        nested: Any = data
        for key in ("agent_log", "agent_backend", "usage", "total_tokens"):
            nested = nested.get(key) if isinstance(nested, dict) else None
        value = nested
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _snapshot_models(session: Session, snapshot_ids: set[str]) -> dict[str, tuple[str, str]]:
    """Model of each agent configuration snapshot, read as raw JSON: a snapshot written by an
    older schema must not stop the rollup by failing validation."""
    if not snapshot_ids:
        return {}
    raw_config = sa.type_coerce(AgentConfigSnapshot.__table__.c.config_snapshot, sa.Text)
    models: dict[str, tuple[str, str]] = {}
    for snapshot_id, raw in session.execute(
        sa.select(AgentConfigSnapshot.id, raw_config).where(AgentConfigSnapshot.id.in_(sorted(snapshot_ids)))
    ):
        model = _json(raw).get("model")
        if isinstance(model, dict):
            models[str(snapshot_id)] = (str(model.get("model_provider") or ""), str(model.get("model") or ""))
    return models


def _message_calls(session: Session, start: datetime, end: datetime) -> Iterator[Call]:
    rows = session.execute(
        sa.select(
            Message.app_id,
            Message.created_at,
            Message.status,
            Message.error,
            Message.invoke_from,
            Message.model_provider,
            Message.model_id,
            Message.provider_response_latency,
            Message.message_tokens,
            Message.answer_tokens,
        )
        .where(Message.created_at >= start, Message.created_at < end, Message.model_id.is_not(None))
        .execution_options(yield_per=_STREAM_BATCH)
    ).all()
    app_ids = sorted({str(row.app_id) for row in rows})
    tenants: dict[str, str] = {}
    if app_ids:
        for app_id, tenant_id, mode in session.execute(
            sa.select(App.id, App.tenant_id, App.mode).where(App.id.in_(app_ids))
        ):
            if mode != AppMode.RAG_PIPELINE:
                tenants[str(app_id)] = str(tenant_id)
    for row in rows:
        tenant_id = tenants.get(str(row.app_id))
        if tenant_id is None:
            continue
        status = str(row.status or MessageStatus.NORMAL)
        yield Call(
            tenant_id=tenant_id,
            created_at=row.created_at,
            provider=str(row.model_provider or ""),
            model=str(row.model_id or ""),
            source=OpsModelSource.DEBUGGER if str(row.invoke_from or "") == "debugger" else OpsModelSource.RUN,
            failed=bool(row.error) or status == MessageStatus.ERROR,
            latency=float(row.provider_response_latency or 0.0),
            tokens=int(row.message_tokens or 0) + int(row.answer_tokens or 0),
        )


def _node_calls(session: Session, start: datetime, end: datetime) -> Iterator[Call]:
    """Model-calling nodes of the workflow runs created in the hour, found through
    ``workflow_run_id`` -- the node table has no time index of its own."""
    wr = WorkflowRun.__table__
    wne = WorkflowNodeExecutionModel.__table__
    rows = session.execute(
        sa.select(
            wr.c.tenant_id,
            wr.c.created_at,
            wr.c.triggered_from,
            wne.c.node_type,
            wne.c.status,
            wne.c.elapsed_time,
            wne.c.process_data,
            wne.c.execution_metadata,
        )
        .select_from(wr)
        .join(wne, wne.c.workflow_run_id == wr.c.id)
        .where(
            wr.c.created_at >= start,
            wr.c.created_at < end,
            wr.c.triggered_from.not_in(_PIPELINE_TRIGGERS),
            wne.c.node_type.in_([*_LLM_NODE_TYPES, _AGENT_NODE_TYPE]),
            wne.c.status.in_(sorted(_FINISHED_NODE)),
        )
        .execution_options(yield_per=_STREAM_BATCH)
    ).all()

    snapshot_ids = {
        str(_json(row.process_data).get("agent_config_snapshot_id"))
        for row in rows
        if row.node_type == _AGENT_NODE_TYPE and _json(row.process_data).get("agent_config_snapshot_id")
    }
    snapshots = _snapshot_models(session, snapshot_ids)
    for row in rows:
        if row.node_type == _AGENT_NODE_TYPE:
            snapshot_id = _json(row.process_data).get("agent_config_snapshot_id")
            provider, model = snapshots.get(str(snapshot_id), ("", "")) if snapshot_id else ("", "")
        else:
            provider, model = _llm_model(row.process_data)
        yield Call(
            tenant_id=str(row.tenant_id),
            created_at=row.created_at,
            provider=provider,
            model=model,
            source=OpsModelSource.DEBUGGER if row.triggered_from in _DEBUG_TRIGGERS else OpsModelSource.RUN,
            failed=str(row.status) in _FAILED_NODE,
            latency=float(row.elapsed_time or 0.0),
            tokens=metadata_tokens(row.execution_metadata),
        )


def collect(session: Session, start: datetime, end: datetime) -> Iterator[Call]:
    yield from _message_calls(session, start, end)
    yield from _node_calls(session, start, end)


def rollup_model_hour(session: Session, start: datetime, end: datetime) -> int:
    rows: dict[tuple[str, str, str, str], _Counters] = {}
    for call in collect(session, start, end):
        key = (call.tenant_id, call.provider[:255], call.model[:255], call.source.value)
        rows.setdefault(key, _Counters()).add(call)

    session.execute(
        sa.delete(OpsModelHourlyStat).where(
            OpsModelHourlyStat.bucket_start >= start, OpsModelHourlyStat.bucket_start < end
        )
    )
    if rows:
        session.execute(
            sa.insert(OpsModelHourlyStat),
            [
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "bucket_start": start,
                    "provider": provider,
                    "model": model,
                    "source": source,
                    "calls": counters.calls,
                    "failed": counters.failed,
                    "latency_sum": counters.latency_sum,
                    "latency_hist": counters.hist,
                    "total_tokens": counters.total_tokens,
                }
                for (tenant_id, provider, model, source), counters in rows.items()
            ],
        )
    return len(rows)
