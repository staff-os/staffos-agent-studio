"""Messages of chat, agent-chat and completion apps, collected for the local store.

Upstream's collection covers an Agent app's messages and workflow runs. A message of the older app
types -- a chat assistant, its agent variant, a text generator -- is frozen nowhere: no run is
started for it, and its terminal (``MessageTraceInfo``) goes only to the legacy exporters of an app
that has a provider. For an app that has none, this module collects the message when its terminal
reaches the worker (``application_trace.message_terminal`` in ``runtime_bridge.capture_terminal``).

* The run is frozen then, through upstream's own ``ApplicationTraceRepository.start``, so it is the
  same local-only record every other collected source has (``collection.is_local_only``). Nothing
  needs it earlier: no agent backend sends spans for these messages.
* The tree is the message and the model requests it made. A chat or completion message made one,
  placed where it was: the last ``provider_response_latency`` seconds of the message, after
  whatever came first (retrieval, moderation). Its inputs are the prompt as saved for that request
  (``Message.message``): system prompt, retrieved context, history and query, ``{role, text}`` each.
* An agent-chat message is its rounds instead (``MessageAgentThought``): each a model request with
  its own tokens and what it said, then the tools it called, one after another, with their inputs,
  outputs, errors and time. The saved prompt is the last request's, so only that round carries it.
  A request whose latency was not recorded takes the rest of its round.
* It is then handed on the way an Agent run's terminal is: ``repository.terminal`` and
  ``ApplicationTracingService.schedule``, whose ``deliver`` assembles it (there are no invocations)
  and ``collection.keep_assembled`` keeps it.

Upstream drops the model span of an Agent message (``remap_outer_trace(agent_message=True)``),
because an Agent's model requests come from the agent backend. These messages have no other, so
the tree is remapped as a workflow's is.

What is not in the tree: retrieval as a step of its own -- its timing is not recorded, and what it
found is in the prompt the model received; and an app that exports to a provider, which keeps
upstream's legacy path untouched.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from dify_trace_sdk.ids import span_id_for, trace_id_for
from dify_trace_sdk.model import Span as CanonicalSpan
from dify_trace_sdk.model import SpanKind as CanonicalSpanKind
from dify_trace_sdk.model import SpanStatus as CanonicalSpanStatus
from dify_trace_sdk.model import Trace as CanonicalTrace
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from configs import dify_config
from core.db.session_factory import get_session_maker
from libs.datetime_utils import naive_utc_now
from models.model import App, AppMode, Message, MessageAgentThought
from services.tracing.records import MessageTraceInfo

from .collection import MESSAGE_MODES, is_local_only
from .lookup import has_external_destination

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCall:
    name: str
    inputs: Any
    outputs: Any
    error: str | None
    seconds: float


@dataclass(frozen=True)
class Round:
    """One round of an agent-chat message: a model request and the tools it called."""

    position: int
    started_at: datetime
    #: The model request's own latency, in seconds.
    latency: float
    text: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    price: Decimal | None
    currency: str | None
    tools: tuple[ToolCall, ...]

    @classmethod
    def of(cls, thought: MessageAgentThought) -> Round:
        meta, inputs, outputs = thought.tool_meta, thought.tool_inputs_dict, thought.tool_outputs_dict
        tools = []
        for name in thought.tools:
            tool_meta = meta.get(name)
            tool_meta = tool_meta if isinstance(tool_meta, Mapping) else {}
            error = tool_meta.get("error")
            seconds = tool_meta.get("time_cost")
            tools.append(
                ToolCall(
                    name=name,
                    inputs=inputs.get(name),
                    outputs=outputs.get(name),
                    error=error if isinstance(error, str) and error else None,
                    seconds=float(seconds) if isinstance(seconds, (int, float)) and seconds > 0 else 0.0,
                )
            )
        return cls(
            position=thought.position,
            started_at=thought.created_at,
            latency=max(thought.latency or 0.0, 0.0),
            text=thought.thought or thought.answer or "",
            prompt_tokens=thought.message_token or 0,
            completion_tokens=thought.answer_token or 0,
            total_tokens=thought.tokens or 0,
            price=thought.total_price,
            currency=thought.currency,
            tools=tuple(tools),
        )


@dataclass(frozen=True)
class Facts:
    """What the database holds about a message beyond its terminal."""

    query: str
    inputs: Mapping[str, Any]
    #: The model request's latency, in seconds; ``None`` when it was never recorded.
    latency: float | None
    price: Decimal | None
    currency: str | None
    rounds: tuple[Round, ...]


def collect(info: MessageTraceInfo) -> bool:
    """Collect ``info``'s message for the local store; ``True`` when it is collected here.

    ``False`` hands the terminal back to upstream as it came: not a message of these app types, an
    app with an external destination, a run upstream froze its own way. A database error is
    raised for the bridge to retry; anything else is logged and handed back, so the message loses
    its local trace and nothing upstream would have done with it.
    """
    message_id = info.message_data.id
    if not message_id:
        return False
    try:
        return _collect(info, message_id)
    except SQLAlchemyError:
        raise
    except Exception as error:
        logger.warning("Message trace not collected: message_id=%s error_type=%s", message_id, type(error).__name__)
        return False


def _collect(info: MessageTraceInfo, message_id: str) -> bool:
    factory = get_session_maker()
    with factory() as session:
        found = session.execute(
            select(Message, App).join(App, App.id == Message.app_id).where(Message.id == message_id)
        ).first()
        if found is None:
            return False
        message, app = found
        if app.mode not in MESSAGE_MODES or has_external_destination(session, tenant_id=app.tenant_id, app_id=app.id):
            return False
        thoughts = (
            session.scalars(
                select(MessageAgentThought)
                .where(MessageAgentThought.message_id == message_id)
                .order_by(MessageAgentThought.position)
            ).all()
            if app.mode == AppMode.AGENT_CHAT
            else ()
        )
        facts = Facts(
            query=message.query or "",
            # As persisted: a file input stays the mapping it was saved as, rather than being
            # resolved into a ``File`` that the trace would only print.
            inputs=dict(message._inputs or {}),
            latency=message.provider_response_latency,
            price=message.total_price,
            currency=message.currency,
            rounds=tuple(Round.of(thought) for thought in thoughts),
        )
        tenant_id, app_id, conversation_id = app.tenant_id, app.id, message.conversation_id

    # Built before the run is frozen: a tree that cannot be built leaves no run waiting for it.
    tree = build(info, message_id, facts)
    from extensions.ext_application_services import application_services

    service = application_services().tracing.agent_traces
    run = service.start(
        workflow_id=None,
        tenant_id=tenant_id,
        app_id=app_id,
        source_kind="message",
        source_id=message_id,
        session_id=conversation_id or message_id,
    )
    if run is None or not is_local_only(run):
        return False
    if run.state not in {"collecting", "ready"} or run.outer_trace is not None:
        # A terminal delivered twice: the first one is already on its way.
        return True
    service._change(run, lambda current: current.capture_terminal(tree, now=naive_utc_now()))
    service._schedule(run.id)
    return True


def on_its_way(session: Session, *, tenant_id: str, app_id: str, message_id: str) -> bool:
    """Whether a message with no run yet is about to have one: its terminal has not arrived.

    Its run is frozen only when the terminal reaches the worker, seconds after the answer -- the
    trace queue's batch interval and the task. A message of an app collected here that changed
    within the collection timeout is reported as being collected, so a log opened right after the
    answer waits for the trace; an older one, from before collection, never will have one.
    """
    if not (dify_config.STAFFOS_AGENT_TRACE_ENABLED and dify_config.OPS_AGENT_TRACE_ENABLED):
        # Upstream's tracing off: no terminal is ever handed over, so none is on its way.
        return False
    found = session.execute(
        select(Message.updated_at, App.mode)
        .join(App, App.id == Message.app_id)
        .where(Message.id == message_id, Message.app_id == app_id, App.tenant_id == tenant_id)
    ).first()
    if found is None:
        return False
    updated_at, mode = found
    if mode not in MESSAGE_MODES or has_external_destination(session, tenant_id=tenant_id, app_id=app_id):
        return False
    return updated_at + timedelta(seconds=dify_config.OPS_AGENT_TRACE_COLLECTION_TIMEOUT) > naive_utc_now()


def _price(value: Decimal | None) -> str | None:
    """A price as the viewer prints it: the numeric columns hand a zero back as ``Decimal("0E-7")``."""
    return None if value is None else format(value.normalize(), "f")


def _status(error: str | None) -> CanonicalSpanStatus:
    return CanonicalSpanStatus.ERROR if error else CanonicalSpanStatus.OK


def build(info: MessageTraceInfo, message_id: str, facts: Facts) -> CanonicalTrace:
    """The message's tree, before ``remap_outer_trace`` gives it the run's ids.

    The root's id is the message's own, which is what upstream's ``start`` derived the run's root
    span id from.
    """
    message = info.message_data
    model_provider = getattr(message, "model_provider", None)
    model_name = getattr(message, "model_id", None)
    started_at = info.start_time or datetime.now()
    ended_at = info.end_time or started_at
    error = info.error or None
    model = {"model_provider": model_provider, "model_name": model_name}
    root = CanonicalSpan(
        span_id=span_id_for(message_id),
        parent_span_id=None,
        name="message",
        kind=CanonicalSpanKind.CHAIN,
        start_time=started_at,
        end_time=ended_at,
        inputs={"query": facts.query, **({"inputs": dict(facts.inputs)} if facts.inputs else {})},
        outputs=info.outputs,
        status=_status(error),
        error=error,
        attributes={
            **info.metadata,
            "trace_entity_type": "message",
            **model,
            "prompt_tokens": info.message_tokens,
            "completion_tokens": info.answer_tokens,
            "total_tokens": info.total_tokens,
        },
    )
    request_name = f"chat {model_name}" if model_name else "chat"
    if facts.rounds:
        children = _rounds(root, facts.rounds, prompt=info.inputs, name=request_name, model=model)
    else:
        latency = facts.latency if facts.latency is not None and facts.latency > 0 else None
        request_start = max(started_at, ended_at - timedelta(seconds=latency)) if latency else started_at
        children = [
            CanonicalSpan(
                span_id=span_id_for(f"{message_id}:request"),
                parent_span_id=root.span_id,
                name=request_name,
                kind=CanonicalSpanKind.LLM,
                start_time=request_start,
                end_time=ended_at,
                inputs=info.inputs,
                outputs=info.outputs,
                status=_status(error),
                error=error,
                attributes={
                    **model,
                    "prompt_tokens": info.message_tokens,
                    "completion_tokens": info.answer_tokens,
                    "total_tokens": info.total_tokens,
                    "total_price": _price(facts.price),
                    "currency": facts.currency,
                },
            )
        ]
    return CanonicalTrace(
        trace_id=trace_id_for(info.resolved_trace_id or message_id),
        external_trace_id=info.trace_id,
        user_id=None,
        parent=None,
        session_id=str(info.metadata.get("conversation_id") or message_id),
        spans=(root, *children),
    )


def _rounds(
    root: CanonicalSpan, rounds: Sequence[Round], *, prompt: Any, name: str, model: Mapping[str, Any]
) -> list[CanonicalSpan]:
    spans: list[CanonicalSpan] = []
    last = rounds[-1].position
    for number, each in enumerate(rounds):
        latency = each.latency
        if latency <= 0:
            # Not recorded -- some model providers report no latency. The request is then the rest
            # of its round: up to the next round, or the message's end, less its tools' time.
            ends = rounds[number + 1].started_at if number + 1 < len(rounds) else root.end_time
            spent = sum(tool.seconds for tool in each.tools)
            start = each.started_at
            if ends is not None and ends.tzinfo is not None and start.tzinfo is None:
                start = start.replace(tzinfo=UTC)
            latency = max((ends - start).total_seconds() - spent, 0.0) if ends else 0.0
        answered_at = each.started_at + timedelta(seconds=latency)
        calls = [{"name": tool.name, "arguments": tool.inputs} for tool in each.tools]
        spans.append(
            CanonicalSpan(
                span_id=span_id_for(f"{root.span_id}:round-{each.position}"),
                parent_span_id=root.span_id,
                name=name,
                kind=CanonicalSpanKind.LLM,
                start_time=each.started_at,
                end_time=answered_at,
                inputs=prompt if each.position == last else None,
                outputs={"text": each.text, "tool_calls": calls} if calls else each.text,
                status=CanonicalSpanStatus.OK,
                attributes={
                    **model,
                    "prompt_tokens": each.prompt_tokens,
                    "completion_tokens": each.completion_tokens,
                    "total_tokens": each.total_tokens,
                    "total_price": _price(each.price),
                    "currency": each.currency,
                },
            )
        )
        cursor = answered_at
        for index, tool in enumerate(each.tools):
            ended = cursor + timedelta(seconds=tool.seconds)
            spans.append(
                CanonicalSpan(
                    span_id=span_id_for(f"{root.span_id}:round-{each.position}:tool-{index}"),
                    parent_span_id=root.span_id,
                    name=tool.name,
                    kind=CanonicalSpanKind.TOOL,
                    start_time=cursor,
                    end_time=ended,
                    inputs=tool.inputs,
                    outputs=tool.outputs,
                    status=_status(tool.error),
                    error=tool.error,
                    attributes={"gen_ai.tool.name": tool.name},
                )
            )
            cursor = ended
    return spans
