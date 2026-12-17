"""From a console source -- a message, a workflow run, a node execution -- to its local trace.

The same lookup upstream's own status endpoint does, through the same function: a chatflow
message is traced as its workflow run, and a node execution inside a workflow run is traced as
part of that run's tree (``ApplicationTracingService._resolve_status_source``). Reusing it, rather
than copying the rules, keeps "which trace belongs to this log line" one answer in one place.

What a caller gets back is one of four states, because each asks the reader for something
different:

``ready``          the tree is kept; here it is.
``collecting``     the run is still going or its last spans are on their way, or a message's
                   terminal is (``messages.on_its_way``) -- ask again shortly.
``not_collected``  nothing was ever collected for it: a run from before collection was switched
                   on, a run without an Agent or a chat, agent-chat or completion message in an
                   app that exports to a provider, or an app whose provider policy turned Agent
                   spans off. The viewer shows nothing rather than an error.
``unavailable``    collection started and did not finish (the agent backend died mid-run, the
                   tree went over ``OPS_AGENT_TRACE_MAX_SPANS``, ...). ``reason`` is upstream's own
                   code for why, which is the thing worth reading.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from configs import dify_config
from core.db.session_factory import get_session_maker
from models.account import Account
from models.model import App
from services.tracing.collection import TraceRun

from . import content_window, store
from .models import AgentTrace

type TraceState = Literal["ready", "collecting", "not_collected", "unavailable"]
type SourceKind = Literal["message", "workflow", "node"]

_IN_FLIGHT = frozenset({"collecting", "ready", "exporting", "retrying"})


@dataclass(frozen=True)
class Found:
    state: TraceState
    trace: AgentTrace | None = None
    reason: str | None = None
    #: The span to open on: the node execution's own span when the source was a node.
    focus_span_id: str | None = None


def _focus(row: AgentTrace, node_execution_id: str | None) -> str | None:
    if not node_execution_id:
        return None
    for span in row.spans:
        if (span.get("metadata") or {}).get("node_execution_id") == node_execution_id:
            return str(span["id"])
    return None


def find(session: Session, *, tenant_id: str, app_id: str, source_kind: SourceKind, source_id: str) -> Found:
    """Raises upstream's ``TraceCollectionError`` (404) when the source is not this app's."""
    from extensions.ext_application_services import application_services

    service = application_services().tracing.agent_traces
    run, node_execution_id = service._resolve_status_source(
        tenant_id=tenant_id,
        app_id=app_id,
        source_kind=source_kind,
        source_id=source_id,
        node_execution_id=None,
    )
    if run is None and source_kind == "message":
        # A chat, agent-chat or completion message is frozen when its terminal arrives, not before.
        from .messages import on_its_way

        if on_its_way(session, tenant_id=tenant_id, app_id=app_id, message_id=source_id):
            return Found("collecting")
    return _state(session, run, node_execution_id if source_kind == "node" else None)


def _state(session: Session, run: TraceRun | None, node_execution_id: str | None) -> Found:
    if run is None or run.state == "not_collected":
        return Found("not_collected")
    row = store.get(session, tenant_id=run.tenant_id, trace_row_id=run.id)
    if row is not None:
        return Found("ready", trace=row, focus_span_id=_focus(row, node_execution_id))
    if run.state in _IN_FLIGHT:
        return Found("collecting")
    # Accepted without a local row: exported to a provider before local traces were switched on,
    # or kept and then purged. Failed or uncertain: upstream says why in its own words.
    return Found("unavailable", reason=run.error_code or "not_kept")


def _ms(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds() * 1000))


def _price(value: Decimal | None) -> str | None:
    # The Numeric(18, 7) column hands a zero back as Decimal("0E-7"), and str() prints it so;
    # the viewer shows this string as it is.
    return None if value is None else format(value.normalize(), "f")


def serialize(found: Found) -> dict[str, Any]:
    """The console's view of a lookup. Times are offsets from the trace's start, in milliseconds."""
    row = found.trace
    if row is None:
        return {"status": found.state, "reason": found.reason, "trace": None}
    spans = []
    for span in row.spans:
        start = datetime.fromisoformat(span["start_time"])
        end = datetime.fromisoformat(span["end_time"]) if span.get("end_time") else None
        spans.append(
            {
                "id": span["id"],
                "parent_id": span.get("parent_id"),
                "name": span.get("name") or "",
                "kind": span.get("kind") or "chain",
                "status": span.get("status") or "ok",
                "error": span.get("error"),
                "start_offset_ms": _ms(row.started_at, start),
                "duration_ms": _ms(start, end) if end is not None else None,
                "metadata": span.get("metadata") or {},
                "inputs": span.get("inputs"),
                "outputs": span.get("outputs"),
            }
        )
    return {
        "status": found.state,
        "reason": None,
        "trace": {
            "id": row.id,
            "trace_id": row.trace_id,
            "app_id": row.app_id,
            "agent_id": row.agent_id,
            "source_kind": row.source_kind,
            "source_id": row.source_id,
            "status": row.status,
            "error": row.error,
            "started_at": row.started_at.isoformat() + "Z",
            "duration_ms": row.duration_ms,
            "content_captured": row.content_captured,
            "summary": {
                "spans": row.span_count,
                "llm_calls": row.llm_calls,
                "tool_calls": row.tool_calls,
                "tool_errors": row.tool_errors,
                "prompt_tokens": row.prompt_tokens,
                "completion_tokens": row.completion_tokens,
                "total_tokens": row.total_tokens,
                "total_price": _price(row.total_price),
                "currency": row.currency,
            },
            "focus_span_id": found.focus_span_id,
            "spans": spans,
        },
    }


def trace_for(*, tenant_id: str, app_id: str, source_kind: SourceKind, source_id: str) -> dict[str, Any]:
    """``find`` + ``serialize`` in a read-only session of its own, for the console endpoint."""
    with get_session_maker()() as session:
        return serialize(
            find(session, tenant_id=tenant_id, app_id=app_id, source_kind=source_kind, source_id=source_id)
        )


def window_for(*, tenant_id: str, app_id: str) -> dict[str, Any]:
    """The app's content window as the console shows it: open or not, until when, opened by whom."""
    window = content_window.current(tenant_id, app_id)
    with get_session_maker()() as session:
        external = has_external_destination(session, tenant_id=tenant_id, app_id=app_id)
        opener = (
            session.scalar(select(Account.name).where(Account.id == window.opened_by)) if window is not None else None
        )
    return {
        "open": window is not None,
        "expires_at": window.expires_at.isoformat() if window is not None else None,
        "opened_by": {"id": window.opened_by, "name": opener or ""} if window is not None else None,
        "always_on": bool(dify_config.STAFFOS_AGENT_TRACE_CAPTURE_CONTENT),
        "external_destination": external,
        "max_hours": content_window.MAX_HOURS,
    }


def has_external_destination(session: Session, *, tenant_id: str, app_id: str) -> bool:
    """Whether the app sends traces to a provider -- the content window does not apply to it.

    Reads the app's own switch the way upstream freezes it (``ApplicationTraceRepository.start``):
    the policy says enabled. A policy pointing at a provider whose config was since deleted is
    reported as external too; at worst that hides a window that would have applied.
    """
    raw = session.scalar(select(App.tracing).where(App.id == app_id, App.tenant_id == tenant_id))
    try:
        policy = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return False
    return isinstance(policy, dict) and policy.get("enabled") is True
