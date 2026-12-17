"""The seven places upstream's trace collection is joined, and what each one does.

Upstream (``services.tracing``) already does the hard part of collecting an Agent run: it freezes a
policy when the run starts, hands the agent backend an opaque collection context, takes span
batches into a durable inbox with replay and conflict checks, waits for every invocation to
finish, and assembles one parent-before-child ``CanonicalTrace``. What it does with that tree is
send it to an external provider, and when an app has none it freezes ``not_collected`` and the
agent backend sends nothing at all.

So this module changes seven decisions and nothing else (injection points in
``docs/staffos/injection-points.md``):

``application_trace.workflow_collected`` -- ``runtime_bridge.freeze_workflow_run``
    Upstream freezes a workflow or chatflow run only when its graph has an Agent v2 node; every
    other run stays on the legacy path, which exports to the app's provider. An app with no
    external destination has no legacy export to keep, so every one of its runs is frozen too.
    Upstream's own terminal then builds the whole tree -- each node with its inputs and outputs,
    a model node's prompts and tokens, iterations and loops -- which is what an app's run panels
    open. An app *with* a destination keeps upstream's rule, and its other runs export as before.

``application_trace.queue_enabled`` -- ``runtime_bridge.queue_enabled_at_start``
    Upstream queues a run's terminal only for an app whose tracing switch is on. A workflow run
    collected only locally would wait for the reconciler -- a settle period plus a beat, half a
    minute or more -- before its tree could be assembled. Queued like a traced app's, its trace is
    ready seconds after the run ends, which is when someone looking at the run panel wants it. A
    chat, agent-chat or completion message has no run until its terminal arrives, so without the
    queue it would never be collected at all.

``application_trace.message_terminal`` -- ``runtime_bridge.capture_terminal``
    Upstream collects no message of a chat, agent-chat or completion app: nothing freezes a run
    for one, and its terminal goes to the legacy exporters only. For an app with no external
    destination the terminal is taken here instead, frozen and built into a tree of its model
    requests and tool calls (``messages``). Anything else goes on to upstream as it came.

``application_trace.run_frozen`` -- ``ApplicationTraceRepository.start``
    An app with no external destination is collected anyway: ``collecting`` instead of
    ``not_collected``, with Agent spans on. Content follows ``STAFFOS_AGENT_TRACE_CAPTURE_CONTENT``
    or an open content window (``content_window``). An app *with* a destination is left exactly
    as upstream froze it, including its own content setting.

``application_trace.span_ingested`` -- ``ApplicationTraceRepository.ingest``
    A local-only run with content keeps each model request's system prompt whole instead of cut
    at upstream's 16,000 characters (``prompt``). What a run with an external destination stores,
    and so exports, is left as upstream made it.

``application_trace.assembled`` -- ``ApplicationTracingService.deliver``
    Every assembled tree is kept in ``staffos_agent_traces``. A run that has no external
    destination is finished here, as ``accepted``: there is nowhere else to send it, and asking
    the provider dispatcher to export to provider ``""`` would fail it as rejected.

``application_trace.status_run`` -- ``ApplicationTracingService._status_for_run``
    Upstream's "external trace" row in the log panels reads that status endpoint and would show
    a local-only run as "sending to <blank>". Such runs are reported ``not_collected`` there; the
    local viewer has its own endpoint (``controllers/staffos/agent_traces_api.py``).

A local-only run is recognised by its frozen record alone: provider ``""`` with Agent capture on.
Upstream never writes that pair -- a run it does not export has ``capture_agent`` off, and so does
the record it writes when start-up failed -- so no extra column is needed to tell them apart, and
the answer cannot drift from what was frozen.

The handlers are registered with the extension layer, whatever ``STAFFOS_AGENT_TRACE_ENABLED``
says, and only the four that start collecting -- which runs, how soon, what is frozen -- read the
switch. Runs frozen local-only before the switch was turned off still have to be finished and
hidden; leaving them to upstream would mark each one as a failed export to nowhere.

Registration is an explicit ``register()`` rather than decorators run on import: these seven sit
on upstream's collection path, and a test process that merely imports this module must not have
upstream's own tracing tests running through them.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from dify_trace_sdk.errors import ExportRetryableError
from dify_trace_sdk.model import Trace as CanonicalTrace

from configs import dify_config
from core.db.session_factory import get_session_maker
from domain.tracing.trace_run_agg import TraceRunAgg, TraceRunState
from models.model import App, AppMode
from services.tracing.collection import TraceRun
from services.tracing.records import BaseTraceInfo, MessageTraceInfo
from staffos import hooks

from . import content_window, prompt, store

if TYPE_CHECKING:
    from core.app.entities.app_invoke_entities import AdvancedChatAppGenerateEntity, WorkflowAppGenerateEntity

logger = logging.getLogger(__name__)

#: The app modes whose runs are workflow runs, which upstream's terminal builds a whole tree for.
WORKFLOW_MODES = frozenset({AppMode.WORKFLOW, AppMode.ADVANCED_CHAT})

#: The app modes whose messages are collected by ``messages``: everything with a message and no
#: workflow, except an Agent app, which upstream collects itself.
MESSAGE_MODES = frozenset({AppMode.CHAT, AppMode.AGENT_CHAT, AppMode.COMPLETION})


def is_local_only(run: TraceRun | TraceRunAgg) -> bool:
    """Whether ``run`` was collected for the local store alone (see the module docstring)."""
    return run.provider == "" and run.capture_agent is True


def _content_wanted(tenant_id: str, app_id: str) -> bool:
    if dify_config.STAFFOS_AGENT_TRACE_CAPTURE_CONTENT:
        return True
    try:
        return content_window.is_open(tenant_id, app_id)
    except Exception:
        # A Redis hiccup must not cost the run its trace, and it must not turn content on.
        logger.warning("Agent trace content window unreadable; content stays off: app_id=%s", app_id)
        return False


def collect_every_workflow_run(
    collected: bool, *, entity: AdvancedChatAppGenerateEntity | WorkflowAppGenerateEntity
) -> bool:
    """Whether a workflow run is frozen for collection: upstream's answer, or yes for an app with
    nowhere external to send it.

    Runs on the workflow's start path outside upstream's fail-open ``try``, so it never raises: an
    unreadable app policy leaves the run as upstream would, uncollected unless it has an Agent.
    """
    if collected or not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return collected
    from .lookup import has_external_destination

    try:
        config = entity.app_config
        with get_session_maker()() as session:
            return not has_external_destination(session, tenant_id=config.tenant_id, app_id=config.app_id)
    except Exception as error:
        logger.warning("Workflow run not collected: app policy unreadable: error_type=%s", type(error).__name__)
        return False


def hand_over_at_once(enabled: bool, *, app: App | None) -> bool:
    """Whether the runs of ``app`` queue their terminal: upstream's answer, or yes for an app whose
    workflow runs (``collect_every_workflow_run``) or messages (``collect_message``) are collected
    only locally.

    ``enabled`` false is the app's tracing switch off, the very condition they are collected
    locally under. A queued terminal that finds nothing to collect -- the switch went off in
    between, the start-up freeze failed -- falls through to upstream's legacy dispatch, which for
    an app without a provider does nothing.
    """
    if enabled or app is None or not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return enabled
    return app.mode in WORKFLOW_MODES or app.mode in MESSAGE_MODES


def collect_message(captured: bool, *, info: BaseTraceInfo) -> bool:
    """Whether a terminal was taken for the local store: a chat, agent-chat or completion message
    of an app with no external destination (``messages.collect``); otherwise upstream's to handle.

    Raises only a database error, which the bridge turns into a retry of the trace task.
    """
    if captured or not dify_config.STAFFOS_AGENT_TRACE_ENABLED or not isinstance(info, MessageTraceInfo):
        return captured
    from .messages import collect

    return collect(info)


def collect_without_destination(record: TraceRunAgg, *, external_destination: bool) -> TraceRunAgg:
    if external_destination or record.state != "not_collected" or not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return record
    record.state = TraceRunState.COLLECTING
    record.capture_agent = True
    record.capture_content = _content_wanted(record.tenant_id, record.app_id)
    return record


def keep_system_prompt_whole(attributes: dict[str, Any], *, raw: Mapping[str, Any], run: TraceRunAgg) -> dict[str, Any]:
    """``attributes`` as upstream sanitised them, with a local-only run's system prompt uncut.

    ``raw`` is the span's attributes as the agent backend sent them; the batch request limit
    (``OPS_AGENT_TRACE_BATCH_MAX_BYTES``) has already bounded them. This sits on the ingest path,
    where an exception would cost the run its spans, so a failure keeps upstream's cut instead.
    """
    if not run.capture_content or not is_local_only(run) or prompt.SYSTEM_INSTRUCTIONS not in raw:
        return attributes
    try:
        parts = prompt.instruction_parts(raw[prompt.SYSTEM_INSTRUCTIONS])
    except Exception:
        logger.warning("Agent trace system prompt not kept whole: run_id=%s", run.id)
        return attributes
    return {**attributes, prompt.SYSTEM_INSTRUCTIONS: parts}


def keep_assembled(handled: bool, *, run: TraceRunAgg, trace: CanonicalTrace) -> bool:
    """Keep the tree; report ``True`` when the run has nowhere else to go.

    A failure to write is the local-only run's failure and nobody else's: for it, it is retried
    through upstream's own backoff (``RetryableTraceDispatchError``); for a run with an external
    destination it is logged and the export goes ahead without the local copy.
    """
    local_only = is_local_only(run)
    if not local_only and not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return handled
    try:
        store.keep(get_session_maker(), run, trace)
    except Exception as error:
        logger.warning(
            "Local agent trace not written: run_id=%s local_only=%s error_type=%s",
            run.id,
            local_only,
            type(error).__name__,
        )
        if local_only:
            raise ExportRetryableError("Local agent trace store temporarily unavailable") from error
        return handled
    return handled or local_only


def hide_local_only(run: TraceRun | None) -> TraceRun | None:
    return None if run is not None and is_local_only(run) else run


def scope_enabled(enabled: bool, *, tenant_id: str, app_id: str | None) -> bool:
    if enabled or not app_id or not dify_config.STAFFOS_AGENT_TRACE_ENABLED or not dify_config.OPS_AGENT_TRACE_ENABLED:
        return enabled
    from sqlalchemy import select

    try:
        with get_session_maker()() as session:
            app = session.scalar(select(App).where(App.id == app_id, App.tenant_id == tenant_id))
            return hand_over_at_once(False, app=app)
    except Exception:
        logger.warning("读取应用追踪范围失败：app_id=%s", app_id, exc_info=True)
        return enabled


HANDLERS = {
    "application_trace.scope_enabled": scope_enabled,
    "application_trace.workflow_collected": collect_every_workflow_run,
    "application_trace.queue_enabled": hand_over_at_once,
    "application_trace.message_terminal": collect_message,
    "application_trace.run_frozen": collect_without_destination,
    "application_trace.span_ingested": keep_system_prompt_whole,
    "application_trace.assembled": keep_assembled,
    "application_trace.status_run": hide_local_only,
}


_registered = False


def register() -> None:
    """Attach the seven handlers. Idempotent: ``init_app`` can run more than once in a process."""
    global _registered
    if _registered:
        return
    for name, handler in HANDLERS.items():
        hooks.filter_(name)(handler)
    _registered = True
