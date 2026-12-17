"""Writing an assembled tree down, reading it back, and letting it go.

``keep`` is called from the upstream delivery path (``collection.keep_assembled``) once per
assembly. An export that is retried assembles the same tree again, so ``keep`` replaces whatever
row the run already has: the newest assembly of a run is the one kept, and two assemblies of one
run never become two rows.

The totals are what the console lists and what later checks compare against, so they are worked
out here, once, from the tree -- never by scanning spans at read time:

* model requests and tokens count **LLM spans only**. Upstream's normalisation already moves the
  aggregate usage an agent or chain span reports into ``aggregate_*`` keys so that a run's
  tokens are not counted twice (``services.tracing.normalization``); summing every span's
  ``prompt_tokens`` would undo exactly that.
* a tool error is a TOOL span whose status is error. Without captured content the message is the
  generic one upstream substitutes, but the step that failed is still known.

With content captured, a model request's inputs are the messages the model actually received,
system prompt first. Upstream's tree has left the system prompt out, so it is read back from the
run's span batches -- still in upstream's inbox when the tree is assembled -- and put in front by
``prompt.as_sent``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from dify_trace_sdk.model import Span as CanonicalSpan
from dify_trace_sdk.model import SpanKind as CanonicalSpanKind
from dify_trace_sdk.model import SpanStatus as CanonicalSpanStatus
from dify_trace_sdk.model import Trace as CanonicalTrace
from sqlalchemy.orm import Session, sessionmaker

from domain.tracing.trace_run_agg import TraceRunAgg
from libs.datetime_utils import naive_utc_now
from models.application_trace import ApplicationTraceBatch

from . import prompt
from .models import AgentTrace

#: What a failed step says once its content has expired -- the same words upstream uses when
#: content was never captured, so a trace reads the same either way.
CONTENT_EXPIRED_ERROR = "Agent operation failed"

PURGE_BATCH_SIZE = 500


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def _price(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def system_instructions(session: Session, run_id: str) -> dict[str, list[prompt.Part]]:
    """Each span's reported system prompt, by span id, from the run's batches in upstream's inbox."""
    found: dict[str, list[prompt.Part]] = {}
    batches = session.scalars(sa.select(ApplicationTraceBatch.spans).where(ApplicationTraceBatch.run_id == run_id))
    for spans in batches:
        for span in spans:
            attributes = span.get("attributes") if isinstance(span, Mapping) else None
            if not isinstance(attributes, Mapping) or prompt.SYSTEM_INSTRUCTIONS not in attributes:
                continue
            parts = prompt.instruction_parts(attributes[prompt.SYSTEM_INSTRUCTIONS])
            if parts:
                found[str(span.get("span_id"))] = parts
    return found


def _metadata(span: CanonicalSpan) -> dict[str, Any]:
    values = dict(span.attributes)
    if span.usage:
        values.update(span.usage.model_dump())
    if span.cost:
        values.update(total_price=span.cost.amount, currency=span.cost.currency)
    if span.model_name:
        values["model_name"] = span.model_name
    if span.model_provider:
        values["model_provider"] = span.model_provider
    return values


def span_document(span: CanonicalSpan, *, inputs: Any) -> dict[str, Any]:
    """The part of a span the viewer reads, as JSON, with ``inputs`` as the caller worked them out.

    Provider plumbing (``synthetic``, ``can_parent_workflow``, ``publishes_parent_context``,
    ``links``) is left out: it decides how a tree is grafted onto a vendor's, not what happened.
    """
    return {
        "id": span.span_id,
        "parent_id": span.parent_span_id,
        "name": span.name,
        "kind": span.kind.value,
        "status": span.status.value,
        "error": span.error,
        "start_time": _naive_utc(span.start_time).isoformat(),
        "end_time": _naive_utc(span.end_time).isoformat() if span.end_time is not None else None,
        "metadata": _metadata(span),
        "inputs": inputs,
        "outputs": span.outputs,
    }


def _inputs(run: TraceRunAgg, span: CanonicalSpan, instructions: Mapping[str, list[prompt.Part]]) -> Any:
    if not run.capture_content or span.kind != CanonicalSpanKind.LLM:
        return span.inputs
    return prompt.as_sent(span.inputs, instructions.get(span.span_id, []))


def summarize(spans: Iterable[CanonicalSpan]) -> dict[str, Any]:
    """The totals a row carries, read off its spans once."""
    totals: dict[str, Any] = {
        "span_count": 0,
        "llm_calls": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "total_price": None,
        "currency": None,
        "agent_id": None,
    }
    for span in spans:
        totals["span_count"] += 1
        if totals["agent_id"] is None and isinstance(_metadata(span).get("agent_id"), str):
            totals["agent_id"] = _metadata(span)["agent_id"]
        if span.kind == CanonicalSpanKind.TOOL:
            totals["tool_calls"] += 1
            if span.status == CanonicalSpanStatus.ERROR:
                totals["tool_errors"] += 1
        if span.kind != CanonicalSpanKind.LLM:
            continue
        totals["llm_calls"] += 1
        prompt = _int(_metadata(span).get("prompt_tokens"))
        completion = _int(_metadata(span).get("completion_tokens"))
        totals["prompt_tokens"] += prompt
        totals["completion_tokens"] += completion
        totals["total_tokens"] += _int(_metadata(span).get("total_tokens")) or prompt + completion
        price = _price(_metadata(span).get("total_price"))
        if price is not None:
            totals["total_price"] = (totals["total_price"] or Decimal(0)) + price
        currency = _metadata(span).get("currency")
        if totals["currency"] is None and isinstance(currency, str) and currency:
            totals["currency"] = currency[:16]
    return totals


def build(
    run: TraceRunAgg, trace: CanonicalTrace, *, instructions: Mapping[str, list[prompt.Part]]
) -> AgentTrace:
    """The row for one assembled tree. Pure: nothing is read or written.

    ``instructions`` is ``system_instructions`` of the run -- empty when no content was captured.
    """
    root = trace.root
    # Normalise before comparing: the outer spans upstream builds from its own rows carry naive
    # UTC times, the ones the agent backend reports carry aware ones, and one tree has both.
    started_at = min(_naive_utc(span.start_time) for span in trace.spans)
    ended_at = max(_naive_utc(span.end_time or span.start_time) for span in trace.spans)
    totals = summarize(trace.spans)
    return AgentTrace(
        id=run.id,
        tenant_id=run.tenant_id,
        app_id=run.app_id,
        agent_id=totals.pop("agent_id"),
        source_kind=run.source_kind,
        source_id=run.source_id,
        session_id=run.session_id,
        trace_id=trace.trace_id,
        status="error" if root.status == CanonicalSpanStatus.ERROR else "ok",
        error=root.error,
        started_at=started_at,
        ended_at=ended_at,
        duration_ms=max(0, int((ended_at - started_at).total_seconds() * 1000)),
        content_captured=run.capture_content,
        spans=[span_document(span, inputs=_inputs(run, span, instructions)) for span in trace.spans],
        **totals,
    )


def keep(session_factory: sessionmaker[Session], run: TraceRunAgg, trace: CanonicalTrace) -> None:
    """Write ``trace`` down as ``run``'s row, replacing an earlier assembly of the same run."""
    with session_factory.begin() as session:
        # Without captured content the batches hold no system prompt; skip the read.
        row = build(run, trace, instructions=system_instructions(session, run.id) if run.capture_content else {})
        current = session.get(AgentTrace, row.id, with_for_update=True)
        if current is None:
            session.add(row)
            return
        for column in AgentTrace.__table__.columns:
            if column.key not in {"id", "created_at"}:
                setattr(current, column.key, getattr(row, column.key))
        current.updated_at = naive_utc_now()


def get(session: Session, *, tenant_id: str, trace_row_id: str) -> AgentTrace | None:
    return session.scalar(sa.select(AgentTrace).where(AgentTrace.id == trace_row_id, AgentTrace.tenant_id == tenant_id))


def _without_content(spans: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **span,
            "inputs": None,
            "outputs": None,
            "error": CONTENT_EXPIRED_ERROR if span.get("error") else None,
        }
        for span in spans
    ]


def purge(
    session_factory: sessionmaker[Session],
    *,
    retention_days: int,
    content_retention_days: int,
    now: datetime | None = None,
    batch_size: int = PURGE_BATCH_SIZE,
) -> tuple[int, int]:
    """Drop traces past retention, then strip content past its own, shorter retention.

    Returns ``(removed, stripped)``. A zero retention keeps that part for good. Content goes first
    in time and second here only because a trace that is about to be deleted does not need its
    content stripped first.
    """
    now = now or naive_utc_now()
    removed = stripped = 0
    if retention_days > 0:
        cutoff = now - timedelta(days=retention_days)
        while True:
            with session_factory.begin() as session:
                ids = session.scalars(
                    sa.select(AgentTrace.id).where(AgentTrace.created_at < cutoff).limit(batch_size)
                ).all()
                if not ids:
                    break
                session.execute(sa.delete(AgentTrace).where(AgentTrace.id.in_(ids)))
                removed += len(ids)
    if content_retention_days > 0:
        cutoff = now - timedelta(days=content_retention_days)
        while True:
            with session_factory.begin() as session:
                rows = session.scalars(
                    sa.select(AgentTrace)
                    .where(AgentTrace.content_captured.is_(True), AgentTrace.created_at < cutoff)
                    .limit(batch_size)
                ).all()
                if not rows:
                    break
                for row in rows:
                    row.spans = _without_content(row.spans)
                    row.error = CONTENT_EXPIRED_ERROR if row.error else None
                    row.content_captured = False
                    row.updated_at = now
                stripped += len(rows)
    return removed, stripped
