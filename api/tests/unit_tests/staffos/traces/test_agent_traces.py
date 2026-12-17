"""Local traces: the collection hooks, the store, the lookup and retention.

Collection is exercised through upstream's own repository and service against real SQLite rows,
the way ``tests/unit_tests/services/tracing/test_application_trace_collection.py`` does, with the
staffos handlers attached for the test only -- nothing registers them on import.
"""

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from types import SimpleNamespace
from typing import cast, override
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from dify_agent.protocol.tracing import AgentTraceBatch, AgentTraceSpan
from dify_trace_sdk.errors import ExportRetryableError as RetryableTraceDispatchError
from dify_trace_sdk.ids import span_id_for
from dify_trace_sdk.model import Span as CanonicalSpan
from dify_trace_sdk.model import SpanKind as CanonicalSpanKind
from dify_trace_sdk.model import SpanStatus as CanonicalSpanStatus
from dify_trace_sdk.model import Trace as CanonicalTrace
from dify_trace_sdk.provider import SendResult
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from configs.staffos import StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig
from core.app.entities.app_invoke_entities import WorkflowAppGenerateEntity
from extensions import ext_application_services
from extensions.application_services.tracing import build_tracing_services
from libs.datetime_utils import naive_utc_now
from models.application_trace import ApplicationTraceInvocation, ApplicationTraceRun
from models.enums import ConversationFromSource, CreatorUserRole
from models.model import AppMode, Message, MessageAgentThought, TraceAppConfig
from repositories.application_trace_repository import ApplicationTraceRepository
from services.tracing import runtime_bridge
from services.tracing.errors import TraceCollectionNotFoundError
from services.tracing.providers import ProviderConfigCodec
from services.tracing.records import MessageTraceInfo, TraceMessage
from services.tracing.service import ApplicationTracingService
from staffos import hooks
from staffos.traces import collection, content_window, lookup, messages, prompt, store
from staffos.traces.models import AgentTrace
from tests.helpers.unit.model_factories import make_app, make_message, make_workflow

TENANT = str(uuid5(NAMESPACE_URL, "tenant"))


def identifier(value: str) -> str:
    return str(uuid5(NAMESPACE_URL, value))


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.values[key] = value
        self.ttl[key] = ex or 0

    def get(self, key: str) -> bytes | None:
        value = self.values.get(key)
        return value.encode() if value is not None else None

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


class BrokenRedis(FakeRedis):
    @override
    def get(self, key: str) -> bytes | None:
        raise ConnectionError(f"redis down reading {key}")


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(content_window, "redis_client", fake)
    return fake


@pytest.fixture
def hooked(monkeypatch: pytest.MonkeyPatch, config_overrides: Callable[..., None]) -> FakeRedis:
    """The handlers attached, the switch on and Redis faked, for this test only."""
    for name, handler in collection.HANDLERS.items():
        monkeypatch.setitem(hooks._filters, name, [handler])
    config_overrides(
        STAFFOS_AGENT_TRACE_ENABLED=True, STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=False, OPS_AGENT_TRACE_ENABLED=True
    )
    fake = FakeRedis()
    monkeypatch.setattr(content_window, "redis_client", fake)
    return fake


def queues_terminal(app_id: str) -> bool:
    from services.tracing.scopes import UNCORRELATED

    scope = ext_application_services.application_services().tracing.scopes.for_app(
        tenant_id=TENANT, app_id=app_id, user_id=None, correlation=UNCORRELATED
    )
    return scope is not None


def active_service():
    return ext_application_services.application_services().tracing.agent_traces


@pytest.fixture(autouse=True)
def configured_services(sqlite_session_factory, monkeypatch, config_overrides):
    from unittest.mock import Mock

    from extensions.application_services import tracing

    config_overrides(OPS_AGENT_TRACE_ENABLED=True)
    monkeypatch.setattr(tracing, "CeleryTraceEmitter", Mock)
    monkeypatch.setattr(tracing, "schedule_agent_trace_export", Mock())

    services = build_tracing_services(database_client=sqlite_session_factory)
    monkeypatch.setattr(ext_application_services, "application_services", lambda: SimpleNamespace(tracing=services))


@dataclass
class Case:
    repository: ApplicationTraceRepository
    sessions: sessionmaker[Session]
    run: ApplicationTraceRun

    def invocation(self, name: str = "first") -> ApplicationTraceInvocation:
        with self.repository.change(self.run.id, tenant_id=TENANT) as locked:
            assert locked is not None
            return locked.run.open_invocation(
                agent_id=identifier("agent"), node_execution_id=None, attempt=0, call_key=name
            )


def seed(sessions: sessionmaker[Session], name: str, *, provider: bool = False, provider_content: bool = False) -> Case:
    """An Agent app with one message, with or without an external provider configured."""
    app_id, message_id = identifier(f"app-{name}"), identifier(f"message-{name}")
    tracing = (
        json.dumps(
            {
                "enabled": True,
                "tracing_provider": "langfuse",
                "capture_content": provider_content,
                "capture_agent": True,
            }
        )
        if provider
        else None
    )
    with sessions.begin() as session:
        session.add(make_app(app_id=app_id, tenant_id=TENANT, mode=AppMode.AGENT, tracing=tracing))
        session.add(
            make_message(
                message_id=message_id,
                app_id=app_id,
                conversation_id=identifier(f"conversation-{name}"),
                inputs={},
                query="hello",
                message={},
                answer="done",
                message_unit_price=Decimal(0),
                answer_unit_price=Decimal(0),
                currency="USD",
                from_source=ConversationFromSource.CONSOLE,
            )
        )
        if provider:
            session.add(
                TraceAppConfig(
                    app_id=app_id,
                    tracing_provider="langfuse",
                    tracing_config={"host": "https://langfuse.test", "secret_key": "encrypted"},
                )
            )
    repository = ApplicationTraceRepository(sessions)
    run = active_service()._freeze(
        workflow_id=None,
        tenant_id=TENANT,
        app_id=app_id,
        source_kind="message",
        source_id=message_id,
        session_id=f"session-{name}",
    )
    assert run is not None
    return Case(repository, sessions, run)


def _span(
    run: ApplicationTraceRun,
    *,
    parent: str,
    span_id: str,
    name: str,
    start_s: float,
    end_s: float,
    attributes: dict[str, str | int],
    failed: bool = False,
) -> AgentTraceSpan:
    return AgentTraceSpan(
        trace_id=run.trace_id,
        span_id=span_id,
        parent_span_id=parent,
        name=name,
        start_time_ns=int(start_s * 1_000_000_000),
        end_time_ns=int(end_s * 1_000_000_000),
        status="error" if failed else "ok",
        status_message="tool said no" if failed else None,
        attributes=attributes,
    )


def _chat(input_tokens: int, output_tokens: int, price: str) -> dict[str, str | int]:
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": "model-one",
        "gen_ai.usage.input_tokens": input_tokens,
        "gen_ai.usage.output_tokens": output_tokens,
        "dify.llm.total_price": price,
        "dify.llm.currency": "USD",
    }


def run_agent(case: Case) -> None:
    """One Agent turn: two model requests and a tool call that failed, then the run's terminal."""
    run, invocation = case.run, case.invocation()
    agent = "a" * 16
    first_chat = _chat(100, 20, "0.0012") | {"gen_ai.input.messages": "private prompt"}
    batch = AgentTraceBatch(
        run_id=UUID(run.id),
        invocation_id=UUID(invocation.id),
        batch_id=uuid4(),
        final=True,
        spans=[
            _span(
                run,
                parent=invocation.span_id,
                span_id=agent,
                name="Agent execution",
                start_s=1,
                end_s=2.5,
                attributes={"gen_ai.operation.name": "invoke_agent"},
            ),
            _span(run, parent=agent, span_id="b" * 16, name="chat", start_s=1.1, end_s=1.4, attributes=first_chat),
            _span(
                run,
                parent=agent,
                span_id="c" * 16,
                name="execute_tool search",
                start_s=1.5,
                end_s=1.9,
                attributes={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "search"},
                failed=True,
            ),
            _span(
                run,
                parent=agent,
                span_id="d" * 16,
                name="chat",
                start_s=2.0,
                end_s=2.4,
                attributes=_chat(150, 30, "0.0018"),
            ),
        ],
    )
    active_service().ingest(batch)
    finish(case)


def finish(case: Case) -> None:
    """The run's terminal, which hands upstream the outer tree the Agent spans hang under."""
    run = case.run
    # As upstream's message terminal builds it: the start comes from a naive UTC row, the end is
    # aware, and the agent backend's spans above are aware -- one tree with both kinds of time.
    root = CanonicalSpan(
        span_id=run.root_span_id,
        parent_span_id=None,
        name="Agent turn",
        kind=CanonicalSpanKind.CHAIN,
        start_time=datetime.fromtimestamp(0, UTC).replace(tzinfo=None),
        end_time=datetime.fromtimestamp(3, UTC),
        status=CanonicalSpanStatus.OK,
    )
    trace = CanonicalTrace(
        trace_id=run.trace_id,
        session_id=run.session_id,
        user_id=None,
        external_trace_id=None,
        parent=None,
        spans=(root,),
    )
    active_service()._change(run, lambda agg: agg.capture_terminal(trace, now=naive_utc_now()))


#: Longer than upstream's 16,000-character cut, as a prompt with an Agent's own words often is.
LONG_PROMPT = "rule " * 4000
CHAT_SPAN = "b" * 16


def run_model_request(case: Case) -> None:
    """One model request with its system prompt, a system message in its history and a user turn."""
    run, invocation = case.run, case.invocation()
    agent = "a" * 16
    chat = _chat(10, 2, "0") | {
        "gen_ai.system_instructions": json.dumps([{"type": "text", "content": LONG_PROMPT}]),
        "gen_ai.input.messages": json.dumps(
            [
                {"role": "system", "parts": [{"type": "text", "content": "history rule"}]},
                {"role": "user", "parts": [{"type": "text", "content": "hi"}]},
            ]
        ),
    }
    batch = AgentTraceBatch(
        run_id=UUID(run.id),
        invocation_id=UUID(invocation.id),
        batch_id=uuid4(),
        final=True,
        spans=[
            _span(
                run,
                parent=invocation.span_id,
                span_id=agent,
                name="Agent execution",
                start_s=1,
                end_s=2,
                attributes={"gen_ai.operation.name": "invoke_agent"},
            ),
            _span(run, parent=agent, span_id=CHAT_SPAN, name="chat", start_s=1.1, end_s=1.5, attributes=chat),
        ],
    )
    active_service().ingest(batch)
    finish(case)


def chat_inputs(sessions: sessionmaker[Session], run_id: str) -> object:
    row = row_for(sessions, run_id)
    assert row is not None
    return next(span for span in row.spans if span["id"] == CHAT_SPAN)["inputs"]


@pytest.fixture
def exports(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent: list[str] = []

    def provider(_, name):
        def send(config, trace):
            sent.append(name)
            return SendResult("vendor-trace", None, {})

        return SimpleNamespace(send=send)

    monkeypatch.setattr(ApplicationTracingService, "_frozen_provider", provider)
    monkeypatch.setattr(ProviderConfigCodec, "decode", lambda *args: {})
    return sent


def _broken_store(*_args: object) -> None:
    raise RuntimeError("database gone")


def row_for(sessions: sessionmaker[Session], run_id: str) -> AgentTrace | None:
    with sessions() as session:
        return session.get(AgentTrace, run_id)


def trace_of(*, error: str | None = None) -> CanonicalTrace:
    root = CanonicalSpan(
        span_id="1" * 16,
        parent_span_id=None,
        name="Agent turn",
        kind=CanonicalSpanKind.CHAIN,
        start_time=datetime.fromtimestamp(0, UTC),
        end_time=datetime.fromtimestamp(1, UTC),
        status=CanonicalSpanStatus.ERROR if error else CanonicalSpanStatus.OK,
        error=error,
    )
    return CanonicalTrace(
        trace_id="f" * 32, session_id="s", user_id=None, external_trace_id=None, parent=None, spans=(root,)
    )


def local_run(run_id: str) -> ApplicationTraceRun:
    return ApplicationTraceRun(
        id=run_id,
        tenant_id=TENANT,
        app_id=identifier("app"),
        source_kind="message",
        source_id=identifier("message"),
        provider="",
        config_revision="",
        provider_config={},
        trace_id="f" * 32,
        root_span_id="1" * 16,
        session_id="s",
        capture_content=False,
        capture_agent=True,
        state="collecting",
    )


def stored_row(
    row_id: str,
    *,
    spans: list[dict[str, object]],
    content_captured: bool = False,
    error: str | None = None,
    created_at: datetime | None = None,
) -> AgentTrace:
    now = naive_utc_now()
    return AgentTrace(
        id=row_id,
        tenant_id=TENANT,
        app_id=identifier("app"),
        agent_id=None,
        source_kind="message",
        source_id=identifier(f"message-{row_id}"),
        session_id="s",
        trace_id="f" * 32,
        status="error" if error else "ok",
        error=error,
        started_at=now,
        ended_at=now,
        duration_ms=0,
        span_count=len(spans),
        llm_calls=0,
        tool_calls=0,
        tool_errors=0,
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        total_price=None,
        currency=None,
        content_captured=content_captured,
        spans=spans,
        created_at=created_at or now,
    )


# -- freezing the run --------------------------------------------------------------------------


@pytest.mark.usefixtures("hooked")
def test_switch_off_leaves_an_app_without_provider_uncollected(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    case = seed(sqlite_session_factory, "off")
    assert case.run.state == "not_collected"
    assert case.run.capture_agent is False
    assert collection.is_local_only(case.run) is False


@pytest.mark.usefixtures("hooked")
def test_an_app_without_provider_is_collected_for_the_local_store(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    case = seed(sqlite_session_factory, "local")
    assert case.run.state == "collecting"
    assert case.run.provider == ""
    assert case.run.capture_agent is True
    assert case.run.capture_content is False
    assert collection.is_local_only(case.run) is True


@pytest.mark.usefixtures("hooked")
def test_an_app_with_provider_is_frozen_exactly_as_upstream_freezes_it(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    content_window.open_window(TENANT, identifier("app-external"), account_id="someone", hours=1)
    case = seed(sqlite_session_factory, "external", provider=True)
    assert case.run.provider == "langfuse"
    assert case.run.state == "collecting"
    # The content window is for local-only apps; the provider's own setting stands.
    assert case.run.capture_content is False
    assert collection.is_local_only(case.run) is False


@pytest.mark.usefixtures("hooked")
def test_an_open_content_window_keeps_content_for_runs_that_start_inside_it(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    content_window.open_window(TENANT, identifier("app-window"), account_id="someone", hours=2)
    case = seed(sqlite_session_factory, "window")
    assert case.run.capture_content is True


@pytest.mark.usefixtures("hooked")
def test_deployment_wide_content_flag_keeps_content(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=True)
    assert seed(sqlite_session_factory, "always").run.capture_content is True


@pytest.mark.usefixtures("hooked")
def test_unreadable_window_costs_the_run_its_content_not_its_trace(
    sqlite_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(content_window, "redis_client", BrokenRedis())
    case = seed(sqlite_session_factory, "broken-redis")
    assert case.run.state == "collecting"
    assert case.run.capture_content is False


# -- workflow runs of an app -------------------------------------------------------------------

#: A graph with a model node and a tool node and no Agent: upstream alone would not collect it.
PLAIN_GRAPH = {"nodes": [{"id": "llm", "data": {"type": "llm"}}, {"id": "tool", "data": {"type": "tool"}}]}

#: What upstream saves for a model node and its terminal puts in the node's span: the node's own
#: messages, system prompt included, as ``{role, text, files}``.
SAVED_PROMPTS: list[dict[str, object]] = [
    {"role": "system", "text": "Answer in one line.", "files": []},
    {"role": "user", "text": "What is 2+2?", "files": []},
]


@dataclass
class WorkflowApp:
    app_id: str
    workflow_id: str
    #: Only ``app_config`` and ``extras`` of a real generate entity are read on this path.
    entity: WorkflowAppGenerateEntity


def workflow_app(
    sessions: sessionmaker[Session], name: str, *, mode: AppMode = AppMode.WORKFLOW, provider: bool = False
) -> WorkflowApp:
    """A workflow app with its draft, and the generate entity a run of it starts from."""
    app_id, workflow_id = identifier(f"app-{name}"), identifier(f"workflow-{name}")
    tracing = json.dumps({"enabled": True, "tracing_provider": "langfuse"}) if provider else None
    with sessions.begin() as session:
        session.add(make_app(app_id=app_id, tenant_id=TENANT, mode=mode, tracing=tracing, workflow_id=workflow_id))
        session.add(make_workflow(workflow_id=workflow_id, tenant_id=TENANT, app_id=app_id, graph=PLAIN_GRAPH))
        if provider:
            session.add(TraceAppConfig(app_id=app_id, tracing_provider="langfuse", tracing_config={"host": "x"}))
    entity = cast(
        WorkflowAppGenerateEntity,
        SimpleNamespace(app_config=SimpleNamespace(tenant_id=TENANT, app_id=app_id), extras={}),
    )
    return WorkflowApp(app_id, workflow_id, entity)


@pytest.fixture
def bridge(
    monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
) -> ApplicationTraceRepository:
    """Upstream's runtime bridge on the real service and repository, over the test database."""
    repository = ApplicationTraceRepository(sqlite_session_factory)

    return repository


def start_run(app: WorkflowApp, run_name: str) -> str:
    run_id = identifier(f"run-{run_name}")
    runtime_bridge.RuntimeApplicationTracingHooks(active_service()).freeze_workflow_run(
        app.entity,
        workflow_id=app.workflow_id,
        workflow_run_id=run_id,
        conversation_id=None,
        graph_data=PLAIN_GRAPH,
    )
    return run_id


@pytest.mark.usefixtures("hooked")
@pytest.mark.parametrize("mode", [AppMode.WORKFLOW, AppMode.ADVANCED_CHAT])
def test_every_workflow_run_of_an_app_without_provider_is_collected(
    sqlite_session_factory: sessionmaker[Session], bridge: ApplicationTraceRepository, mode: AppMode
) -> None:
    app = workflow_app(sqlite_session_factory, f"plain-{mode.value}", mode=mode)
    run_id = start_run(app, f"plain-{mode.value}")

    run = bridge.source_run(tenant_id=TENANT, app_id=app.app_id, source_kind="workflow", source_id=run_id)
    assert run is not None
    assert run.state == "collecting"
    assert collection.is_local_only(run) is True


@pytest.mark.usefixtures("hooked")
def test_a_workflow_run_of_an_app_with_provider_keeps_upstreams_rule(
    sqlite_session_factory: sessionmaker[Session], bridge: ApplicationTraceRepository
) -> None:
    # Without an Agent it is not frozen: it goes on exporting the legacy way, as upstream has it.
    app = workflow_app(sqlite_session_factory, "exported", provider=True)
    run_id = start_run(app, "exported")
    assert bridge.source_run(tenant_id=TENANT, app_id=app.app_id, source_kind="workflow", source_id=run_id) is None


@pytest.mark.usefixtures("hooked")
def test_switch_off_leaves_workflow_runs_to_upstream(
    sqlite_session_factory: sessionmaker[Session],
    bridge: ApplicationTraceRepository,
    config_overrides: Callable[..., None],
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    app = workflow_app(sqlite_session_factory, "switched-off")
    run_id = start_run(app, "switched-off")
    assert bridge.source_run(tenant_id=TENANT, app_id=app.app_id, source_kind="workflow", source_id=run_id) is None


@pytest.mark.usefixtures("hooked")
def test_an_unreadable_app_leaves_the_run_uncollected_and_the_run_going() -> None:
    # The handler sits outside upstream's fail-open try: it must answer, never raise.
    assert collection.collect_every_workflow_run(False, entity=cast(WorkflowAppGenerateEntity, object())) is False
    assert collection.collect_every_workflow_run(True, entity=cast(WorkflowAppGenerateEntity, object())) is True


@pytest.mark.usefixtures("hooked")
@pytest.mark.parametrize(
    ("mode", "provider", "queued"),
    [
        (AppMode.WORKFLOW, False, True),
        (AppMode.ADVANCED_CHAT, False, True),
        # A message of these has no run until its terminal arrives, which it must therefore send.
        (AppMode.CHAT, False, True),
        (AppMode.AGENT_CHAT, False, True),
        (AppMode.COMPLETION, False, True),
        # An Agent app hands its terminal over by itself.
        (AppMode.AGENT, False, False),
        # Upstream's own answer for an app that exports.
        (AppMode.WORKFLOW, True, True),
    ],
)
def test_a_locally_collected_workflow_run_queues_its_terminal_at_once(
    sqlite_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    mode: AppMode,
    provider: bool,
    queued: bool,
) -> None:
    from extensions.ext_database import db

    app = workflow_app(sqlite_session_factory, f"queue-{mode.value}-{provider}", mode=mode, provider=provider)
    with sqlite_session_factory() as session:
        monkeypatch.setattr(db, "session", session)
        assert queues_terminal(app.app_id) is queued
        assert queues_terminal("missing") is False


@pytest.mark.usefixtures("hooked")
def test_switch_off_queues_as_upstream_does(
    sqlite_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    config_overrides: Callable[..., None],
) -> None:
    from extensions.ext_database import db

    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    app = workflow_app(sqlite_session_factory, "queue-off")
    with sqlite_session_factory() as session:
        monkeypatch.setattr(db, "session", session)
        assert queues_terminal(app.app_id) is False


def workflow_terminal(run: ApplicationTraceRun) -> CanonicalTrace:
    """A run's tree as upstream's workflow terminal builds it: the run, a model node, a tool node."""
    start = datetime.fromtimestamp(0, UTC)

    def node(
        span_id: str,
        name: str,
        kind: CanonicalSpanKind,
        begin: float,
        end: float,
        *,
        metadata: dict[str, object],
        inputs: object = None,
        outputs: object = None,
    ) -> CanonicalSpan:
        return CanonicalSpan(
            span_id=span_id_for(span_id),
            parent_span_id=run.root_span_id,
            name=name,
            kind=kind,
            start_time=start + timedelta(seconds=begin),
            end_time=start + timedelta(seconds=end),
            status=CanonicalSpanStatus.OK,
            inputs=inputs,
            outputs=outputs,
            attributes=metadata,
        )

    root = CanonicalSpan(
        span_id=run.root_span_id,
        parent_span_id=None,
        name=f"workflow_{run.source_id}",
        kind=CanonicalSpanKind.CHAIN,
        start_time=start,
        end_time=start + timedelta(seconds=2),
        status=CanonicalSpanStatus.OK,
    )
    usage = {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13}
    model = node(
        "llm-execution",
        "llm_Answer",
        CanonicalSpanKind.LLM,
        0.1,
        1.1,
        inputs=SAVED_PROMPTS,
        outputs={"text": "4"},
        metadata={"node_execution_id": "llm-execution", **usage},
    )
    tool = node(
        "tool-execution",
        "tool_Search",
        CanonicalSpanKind.TOOL,
        1.2,
        1.9,
        metadata={"node_execution_id": "tool-execution"},
    )
    return CanonicalTrace(
        trace_id=run.trace_id,
        session_id=run.session_id,
        user_id=None,
        external_trace_id=None,
        parent=None,
        spans=(root, model, tool),
    )


@pytest.mark.usefixtures("hooked")
def test_a_workflow_run_without_agent_is_kept_whole_with_its_model_nodes_prompts(
    sqlite_session_factory: sessionmaker[Session],
    bridge: ApplicationTraceRepository,
    exports: list[str],
    config_overrides: Callable[..., None],
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=True)
    app = workflow_app(sqlite_session_factory, "kept")
    run_id = start_run(app, "kept")
    run = bridge.source_run(tenant_id=TENANT, app_id=app.app_id, source_kind="workflow", source_id=run_id)
    assert run is not None
    trace = workflow_terminal(run)
    active_service()._change(run, lambda agg: agg.capture_terminal(trace, now=naive_utc_now()))

    active_service().deliver(run.id)

    assert exports == []
    stored = bridge.load(run.id)
    assert stored is not None
    assert stored.state == "accepted"
    row = row_for(sqlite_session_factory, run.id)
    assert row is not None
    assert (row.source_kind, row.source_id, row.agent_id) == ("workflow", run_id, None)
    assert (row.llm_calls, row.tool_calls, row.total_tokens) == (1, 1, 13)
    assert row.duration_ms == 2000
    model = next(span for span in row.spans if span["id"] == span_id_for("llm-execution"))
    # Already what the node sent: no agent-backend rule rewrites it, the system prompt stays.
    assert model["inputs"] == SAVED_PROMPTS
    assert model["outputs"] == {"text": "4"}


# -- messages of chat, agent-chat and completion apps ------------------------------------------

#: What upstream saves for a chat message's model request (``Message.message``): system prompt,
#: retrieved context and query, as ``{role, text, files}``.
MESSAGE_PROMPTS: list[dict[str, object]] = [
    {"role": "system", "text": "Answer from the context.\n<context>Paris is in France.</context>", "files": []},
    {"role": "user", "text": "Where is Paris?", "files": []},
]

#: Message times as the database keeps them: naive UTC.
SENT_AT = datetime(2026, 11, 8, 12, 0, 0)


def message_app(
    sessions: sessionmaker[Session], name: str, *, mode: AppMode = AppMode.CHAT, provider: bool = False
) -> Message:
    """An app of ``mode`` with one message answered in 4 seconds, 1.5 of them the model's."""
    app_id, message_id = identifier(f"app-{name}"), identifier(f"message-{name}")
    tracing = json.dumps({"enabled": True, "tracing_provider": "langfuse"}) if provider else None
    message = make_message(
        message_id=message_id,
        app_id=app_id,
        conversation_id=identifier(f"conversation-{name}"),
        inputs={"city": "Paris"},
        query="Where is Paris?",
        message=MESSAGE_PROMPTS,
        answer="In France.",
        message_unit_price=Decimal(0),
        answer_unit_price=Decimal(0),
        total_price=Decimal("0.0003"),
        currency="USD",
        from_source=ConversationFromSource.CONSOLE,
        message_tokens=40,
        answer_tokens=3,
        provider_response_latency=1.5,
        created_at=SENT_AT,
        updated_at=SENT_AT + timedelta(seconds=4),
    )
    message.model_provider, message.model_id = "openai", "model-one"
    with sessions.begin() as session:
        session.add(make_app(app_id=app_id, tenant_id=TENANT, mode=mode, tracing=tracing))
        session.add(message)
        if provider:
            session.add(TraceAppConfig(app_id=app_id, tracing_provider="langfuse", tracing_config={"host": "x"}))
    return message


def message_terminal(message: Message, *, error: str = "") -> MessageTraceInfo:
    """The terminal upstream's ``message_trace`` makes of ``message`` and the worker hands over."""
    return MessageTraceInfo(
        message_id=message.id,
        message_data=TraceMessage.model_validate(message, from_attributes=True),
        file_list=[],
        gen_ai_server_time_to_first_token=None,
        llm_streaming_time_to_generate=None,
        is_streaming_request=False,
        conversation_model="chat",
        conversation_mode="chat",
        message_tokens=40,
        answer_tokens=3,
        total_tokens=43,
        error=error,
        inputs=MESSAGE_PROMPTS,
        outputs="In France.",
        start_time=SENT_AT,
        end_time=SENT_AT + timedelta(seconds=4),
        metadata={"conversation_id": message.conversation_id, "message_id": message.id, "app_id": message.app_id},
    )


@pytest.fixture
def scheduled(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The runs handed to the export task, which is not run here."""
    runs: list[str] = []
    monkeypatch.setattr(active_service(), "_schedule_export", runs.append)
    return runs


def message_run(sessions: sessionmaker[Session], message: Message) -> ApplicationTraceRun | None:
    return ApplicationTraceRepository(sessions).source_run(
        tenant_id=TENANT, app_id=message.app_id, source_kind="message", source_id=message.id
    )


def spans_by_name(row: AgentTrace) -> dict[str, dict[str, object]]:
    return {str(span["name"]): span for span in row.spans}


@pytest.mark.usefixtures("hooked")
@pytest.mark.parametrize("mode", [AppMode.CHAT, AppMode.COMPLETION])
def test_a_message_is_collected_as_the_model_request_it_made(
    sqlite_session_factory: sessionmaker[Session],
    scheduled: list[str],
    exports: list[str],
    config_overrides: Callable[..., None],
    mode: AppMode,
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=True)
    message = message_app(sqlite_session_factory, f"asked-{mode.value}", mode=mode)

    assert active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message)) is True

    run = message_run(sqlite_session_factory, message)
    assert run is not None
    assert collection.is_local_only(run) is True
    assert run.session_id == message.conversation_id
    assert scheduled == [run.id]
    active_service().deliver(run.id)
    assert exports == []
    row = row_for(sqlite_session_factory, run.id)
    assert row is not None
    assert (row.source_kind, row.source_id, row.status) == ("message", message.id, "ok")
    assert (row.llm_calls, row.tool_calls, row.total_tokens) == (1, 0, 43)
    assert row.total_price == Decimal("0.0003")
    assert row.duration_ms == 4000
    by_name = spans_by_name(row)
    assert set(by_name) == {"message", "chat model-one"}
    root, request = by_name["message"], by_name["chat model-one"]
    assert root["inputs"] == {"query": "Where is Paris?", "inputs": {"city": "Paris"}}
    assert root["outputs"] == "In France."
    assert request["parent_id"] == root["id"]
    # The model's own 1.5 seconds, at the end of the message.
    started = datetime.fromisoformat(str(request["start_time"]))
    assert started - datetime.fromisoformat(str(root["start_time"])) == timedelta(seconds=2.5)
    # The prompt as saved for the request: the system prompt and its context stay.
    assert request["inputs"] == MESSAGE_PROMPTS
    assert request["outputs"] == "In France."
    assert cast(dict[str, object], request["metadata"])["total_price"] == "0.0003"


@pytest.mark.usefixtures("hooked", "scheduled")
def test_a_failed_message_is_collected_as_failed(sqlite_session_factory: sessionmaker[Session]) -> None:
    message = message_app(sqlite_session_factory, "failed")
    assert (
        active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message, error="model said no"))
        is True
    )
    run = message_run(sqlite_session_factory, message)
    assert run is not None
    active_service().deliver(run.id)
    row = row_for(sqlite_session_factory, run.id)
    assert row is not None
    assert row.status == "error"
    # Content is off: the error is upstream's generic one, the prompt is not kept.
    request = spans_by_name(row)["chat model-one"]
    assert request["status"] == "error"
    assert request["inputs"] is None


def thought(
    message: Message,
    position: int,
    *,
    at: float,
    latency: float,
    text: str,
    tokens: tuple[int, int],
    tool: str | None = None,
    tool_input: dict[str, object] | None = None,
    observation: dict[str, object] | None = None,
    tool_meta: dict[str, object] | None = None,
) -> MessageAgentThought:
    row = MessageAgentThought(
        message_id=message.id,
        position=position,
        created_by_role=CreatorUserRole.ACCOUNT,
        created_by=identifier("account"),
        thought=text,
        tool=tool,
        tool_input=json.dumps(tool_input) if tool_input is not None else None,
        observation=json.dumps(observation) if observation is not None else None,
        tool_meta_str=json.dumps(tool_meta or {}),
        message_token=tokens[0],
        answer_token=tokens[1],
        tokens=sum(tokens),
        total_price=Decimal("0.0001"),
        currency="USD",
        latency=latency,
    )
    row.created_at = SENT_AT + timedelta(seconds=at)
    return row


@pytest.mark.usefixtures("hooked", "scheduled")
def test_an_agent_chat_message_is_collected_as_its_rounds(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=True)
    message = message_app(sqlite_session_factory, "agent-chat", mode=AppMode.AGENT_CHAT)
    with sqlite_session_factory.begin() as session:
        session.add(
            thought(
                message,
                1,
                at=0.2,
                latency=1.0,
                text="I should look it up.",
                tokens=(30, 5),
                tool="search;weather",
                tool_input={"search": {"q": "Paris"}, "weather": {"city": "Paris"}},
                observation={"search": "Paris is in France.", "weather": "sunny"},
                tool_meta={"search": {"time_cost": 0.5}, "weather": {"time_cost": 0.25, "error": "quota"}},
            )
        )
        session.add(thought(message, 2, at=2.0, latency=1.5, text="In France.", tokens=(60, 3)))

    assert active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message)) is True

    run = message_run(sqlite_session_factory, message)
    assert run is not None
    active_service().deliver(run.id)
    row = row_for(sqlite_session_factory, run.id)
    assert row is not None
    # Each round's own tokens, not the message's total counted again.
    assert (row.llm_calls, row.tool_calls, row.tool_errors, row.total_tokens) == (2, 2, 1, 98)
    root = next(span for span in row.spans if span["parent_id"] is None)
    steps = [span for span in row.spans if span["parent_id"] == root["id"]]
    assert [(span["kind"], span["name"]) for span in steps] == [
        ("llm", "chat model-one"),
        ("tool", "search"),
        ("tool", "weather"),
        ("llm", "chat model-one"),
    ]
    first, search, weather, last = steps
    assert first["outputs"] == {
        "text": "I should look it up.",
        "tool_calls": [
            {"name": "search", "arguments": {"q": "Paris"}},
            {"name": "weather", "arguments": {"city": "Paris"}},
        ],
    }
    # Only the last request's prompt is saved; the first round's is not made up.
    assert first["inputs"] is None
    assert last["inputs"] == MESSAGE_PROMPTS
    # The tools ran one after the other once the model had answered.
    starts = [datetime.fromisoformat(str(span["start_time"])) for span in (first, search, weather)]
    assert [b - a for a, b in itertools.pairwise(starts)] == [timedelta(seconds=1.0), timedelta(seconds=0.5)]
    assert (search["inputs"], search["outputs"], search["status"]) == ({"q": "Paris"}, "Paris is in France.", "ok")
    assert (weather["status"], weather["error"]) == ("error", "quota")


def test_a_round_without_a_recorded_latency_takes_the_rest_of_its_round() -> None:
    # Some model providers record no latency on a thought; a 0ms request would misplace the round.
    message = make_message(
        message_id="unrecorded", app_id="app", conversation_id="conversation", query="q", answer="a", created_at=SENT_AT
    )
    message.model_id = "model-one"

    def round_(position: int, at: float, tools: tuple[messages.ToolCall, ...] = ()) -> messages.Round:
        return messages.Round(
            position=position,
            started_at=SENT_AT + timedelta(seconds=at),
            latency=0.0,
            text="",
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            # What a numeric column hands back for a free request.
            price=Decimal("0E-7"),
            currency="USD",
            tools=tools,
        )

    search = messages.ToolCall(name="search", inputs={}, outputs="", error=None, seconds=0.5)
    facts = messages.Facts(
        query="q",
        inputs={},
        latency=None,
        price=None,
        currency=None,
        rounds=(round_(1, 0.2, (search,)), round_(2, 2.0)),
    )

    trace = messages.build(message_terminal(message), "unrecorded", facts)

    took = {span.span_id: span.end_time - span.start_time for span in trace.spans if span.end_time}
    # Up to the next round less its tool; the last one up to the message's end (4s).
    assert took[span_id_for(f"{span_id_for('unrecorded')}:round-1")] == timedelta(seconds=1.3)
    assert took[span_id_for(f"{span_id_for('unrecorded')}:round-2")] == timedelta(seconds=2.0)
    # Prices read as plain decimals, not in the column's exponent form.
    assert {span.attributes.get("total_price") for span in trace.spans if span.kind == CanonicalSpanKind.LLM} == {"0"}


@pytest.mark.usefixtures("hooked")
def test_a_terminal_delivered_twice_is_collected_once(
    sqlite_session_factory: sessionmaker[Session], scheduled: list[str]
) -> None:
    message = message_app(sqlite_session_factory, "twice")
    assert active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message)) is True
    assert active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message)) is True
    run = message_run(sqlite_session_factory, message)
    assert run is not None
    assert scheduled == [run.id]


@pytest.mark.usefixtures("hooked")
def test_a_message_of_an_app_with_provider_is_left_to_upstream(
    sqlite_session_factory: sessionmaker[Session], scheduled: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    message = message_app(sqlite_session_factory, "exported-message", provider=True)
    assert active_service().capture_terminal(tenant_id=TENANT, info=message_terminal(message)) is False
    assert message_run(sqlite_session_factory, message) is None
    assert scheduled == []


@pytest.mark.usefixtures("hooked", "scheduled")
@pytest.mark.parametrize("mode", [AppMode.AGENT, AppMode.ADVANCED_CHAT])
def test_a_message_of_an_agent_or_chatflow_app_is_left_to_upstream(
    sqlite_session_factory: sessionmaker[Session], mode: AppMode
) -> None:
    # An Agent app's message is upstream's own; a chatflow message is part of its workflow run.
    message = message_app(sqlite_session_factory, f"theirs-{mode.value}", mode=mode)
    assert collection.collect_message(False, info=message_terminal(message)) is False
    assert message_run(sqlite_session_factory, message) is None


@pytest.mark.usefixtures("hooked", "scheduled")
def test_switch_off_leaves_messages_to_upstream(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    message = message_app(sqlite_session_factory, "message-switched-off")
    assert collection.collect_message(False, info=message_terminal(message)) is False
    assert message_run(sqlite_session_factory, message) is None


@pytest.mark.usefixtures("hooked")
def test_a_message_that_cannot_be_built_loses_its_trace_not_its_terminal(
    sqlite_session_factory: sessionmaker[Session], scheduled: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> CanonicalTrace:
        raise ValueError("unexpected shape")

    monkeypatch.setattr(messages, "build", broken)
    message = message_app(sqlite_session_factory, "unbuildable")
    assert collection.collect_message(False, info=message_terminal(message)) is False
    # Nothing was frozen, so no run is left waiting for a tree that will not come.
    assert message_run(sqlite_session_factory, message) is None
    assert scheduled == []


@pytest.mark.usefixtures("hooked")
@pytest.mark.parametrize(
    ("ended_ago", "provider", "state"),
    [
        # Answered a moment ago: its terminal is on its way, and the log waits for it.
        (timedelta(seconds=5), False, "collecting"),
        # From before collection: it never will be.
        (timedelta(days=1), False, "not_collected"),
        # Exported to a provider: never collected here.
        (timedelta(seconds=5), True, "not_collected"),
    ],
)
def test_a_message_whose_terminal_has_not_arrived_reads_as_being_collected(
    sqlite_session_factory: sessionmaker[Session], ended_ago: timedelta, provider: bool, state: str
) -> None:
    message = message_app(sqlite_session_factory, f"pending-{ended_ago}-{provider}", provider=provider)
    with sqlite_session_factory.begin() as session:
        row = session.get(Message, message.id)
        assert row is not None
        row.updated_at = naive_utc_now() - ended_ago

    with sqlite_session_factory() as session:
        found = lookup.find(
            session, tenant_id=TENANT, app_id=message.app_id, source_kind="message", source_id=message.id
        )
    assert found.state == state


# -- delivery ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("hooked")
def test_local_only_run_is_kept_and_never_exported(
    sqlite_session_factory: sessionmaker[Session], exports: list[str]
) -> None:
    case = seed(sqlite_session_factory, "deliver-local")
    run_agent(case)
    active_service().deliver(case.run.id)

    assert exports == []
    stored = case.repository.load(case.run.id)
    assert stored is not None
    assert stored.state == "accepted"
    row = row_for(sqlite_session_factory, case.run.id)
    assert row is not None
    assert (row.source_kind, row.source_id, row.app_id) == ("message", case.run.source_id, case.run.app_id)
    assert row.llm_calls == 2
    assert row.tool_calls == 1
    assert row.tool_errors == 1
    assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (250, 50, 300)
    assert row.total_price == Decimal("0.0030000")
    assert row.currency == "USD"
    assert row.agent_id == identifier("agent")
    assert row.duration_ms == 3000
    assert row.content_captured is False
    assert "private" not in json.dumps(row.spans)


@pytest.mark.usefixtures("hooked")
def test_run_with_provider_keeps_a_local_copy_and_is_still_exported(
    sqlite_session_factory: sessionmaker[Session], exports: list[str]
) -> None:
    case = seed(sqlite_session_factory, "deliver-external", provider=True)
    run_agent(case)
    active_service().deliver(case.run.id)

    assert exports == ["langfuse"]
    stored = case.repository.load(case.run.id)
    assert stored is not None
    assert stored.state == "accepted"
    assert row_for(sqlite_session_factory, case.run.id) is not None


@pytest.mark.usefixtures("hooked")
def test_store_failure_retries_a_local_only_run(
    sqlite_session_factory: sessionmaker[Session], exports: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    case = seed(sqlite_session_factory, "store-down-local")
    run_agent(case)
    monkeypatch.setattr(store, "keep", _broken_store)
    active_service().deliver(case.run.id)

    stored = case.repository.load(case.run.id)
    assert stored is not None
    assert stored.state == "retrying"
    assert exports == []


@pytest.mark.usefixtures("hooked")
def test_store_failure_does_not_hold_up_an_external_export(
    sqlite_session_factory: sessionmaker[Session], exports: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    case = seed(sqlite_session_factory, "store-down-external", provider=True)
    run_agent(case)
    monkeypatch.setattr(store, "keep", _broken_store)
    active_service().deliver(case.run.id)

    stored = case.repository.load(case.run.id)
    assert stored is not None
    assert stored.state == "accepted"
    assert exports == ["langfuse"]


@pytest.mark.usefixtures("hooked")
def test_local_only_runs_frozen_before_the_switch_went_off_are_still_finished(
    sqlite_session_factory: sessionmaker[Session], exports: list[str], config_overrides: Callable[..., None]
) -> None:
    case = seed(sqlite_session_factory, "switched-off-later")
    run_agent(case)
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    active_service().deliver(case.run.id)

    stored = case.repository.load(case.run.id)
    assert stored is not None
    assert stored.state == "accepted"
    assert exports == []


@pytest.mark.usefixtures("hooked")
def test_switch_off_keeps_no_copy_of_an_external_run(
    sqlite_session_factory: sessionmaker[Session], exports: list[str], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    case = seed(sqlite_session_factory, "external-switched-off", provider=True)
    run_agent(case)
    active_service().deliver(case.run.id)

    assert exports == ["langfuse"]
    assert row_for(sqlite_session_factory, case.run.id) is None


def test_a_second_assembly_replaces_the_row_rather_than_adding_one(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    run = local_run(identifier("run-replace"))
    store.keep(sqlite_session_factory, run, trace_of(error="first"))
    store.keep(sqlite_session_factory, run, trace_of(error="second"))
    with sqlite_session_factory() as session:
        rows = session.scalars(select(AgentTrace)).all()
    assert len(rows) == 1
    assert rows[0].error == "second"
    assert rows[0].status == "error"


def test_store_failure_is_retryable_for_local_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "keep", _broken_store)
    with pytest.raises(RetryableTraceDispatchError):
        collection.keep_assembled(False, run=local_run(identifier("run-retry")), trace=trace_of())


# -- the system prompt -------------------------------------------------------------------------


@pytest.mark.usefixtures("hooked", "exports")
def test_a_model_request_reads_as_the_model_received_it(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_CAPTURE_CONTENT=True)
    case = seed(sqlite_session_factory, "prompt-local")
    run_model_request(case)
    active_service().deliver(case.run.id)

    # One leading system message -- the history's, then the instructions, uncut -- then the rest.
    assert chat_inputs(sqlite_session_factory, case.run.id) == [
        {"role": "system", "parts": [{"type": "text", "content": "history rule\n\n" + LONG_PROMPT}]},
        {"role": "user", "parts": [{"type": "text", "content": "hi"}]},
    ]


@pytest.mark.usefixtures("hooked")
def test_a_run_with_provider_keeps_upstreams_cut_of_the_system_prompt(
    sqlite_session_factory: sessionmaker[Session], exports: list[str]
) -> None:
    case = seed(sqlite_session_factory, "prompt-external", provider=True, provider_content=True)
    run_model_request(case)
    active_service().deliver(case.run.id)

    assert exports == ["langfuse"]
    inputs = chat_inputs(sqlite_session_factory, case.run.id)
    assert isinstance(inputs, list)
    system = inputs[0]["parts"][0]["content"]
    assert system.startswith("history rule\n\nrule ")
    assert system.endswith("[truncated]")
    assert len(system) < len("history rule\n\n" + LONG_PROMPT)


@pytest.mark.usefixtures("hooked", "exports")
def test_without_content_no_system_prompt_is_kept(sqlite_session_factory: sessionmaker[Session]) -> None:
    case = seed(sqlite_session_factory, "prompt-off")
    run_model_request(case)
    active_service().deliver(case.run.id)

    assert chat_inputs(sqlite_session_factory, case.run.id) is None
    row = row_for(sqlite_session_factory, case.run.id)
    assert row is not None
    assert "rule rule" not in json.dumps(row.spans)


def test_as_sent_merges_every_system_text_into_one_leading_message() -> None:
    inputs: list[dict[str, object]] = [
        {"role": "user", "parts": [{"type": "text", "content": "first"}]},
        {"role": "system", "parts": [{"type": "text", "content": "a"}, {"type": "text", "content": "  "}]},
        {"role": "assistant", "parts": [{"type": "tool_call", "name": "search", "arguments": {}}]},
    ]
    sent = prompt.as_sent(inputs, [{"type": "text", "content": "b"}, {"type": "text", "content": ""}])
    assert sent == [
        {"role": "system", "parts": [{"type": "text", "content": "a\n\nb"}]},
        inputs[0],
        inputs[2],
    ]


def test_as_sent_gives_each_tool_result_a_message_of_its_own() -> None:
    first = {"type": "tool_call_response", "id": "1", "name": "shell_run", "result": "56088"}
    second = {"type": "tool_call_response", "id": "2", "name": "shell_run", "result": "denied"}
    note = {"type": "text", "content": "keep going"}
    question = {"role": "user", "parts": [{"type": "text", "content": "run it"}]}
    inputs = [question, {"role": "user", "parts": [first, note, second]}]

    # No system content, but the tool results still move out: the model got them as tool messages.
    assert prompt.as_sent(inputs, []) == [
        question,
        {"role": "tool", "parts": [first]},
        {"role": "user", "parts": [note]},
        {"role": "tool", "parts": [second]},
    ]


SYSTEM_P = {"role": "system", "parts": [{"type": "text", "content": "p"}]}


@pytest.mark.parametrize(
    ("inputs", "instructions", "sent"),
    [
        # Nothing to merge: left exactly as it was.
        ([{"role": "user", "parts": []}], [], [{"role": "user", "parts": []}]),
        (None, [], None),
        # No messages reported, only a prompt.
        (None, [{"type": "text", "content": "p"}], [SYSTEM_P]),
        # A prompt string rather than messages is kept after the system message.
        ("hello", [{"type": "text", "content": "p"}], [SYSTEM_P, "hello"]),
        # A workflow model node's saved prompts are what it sent already: left as they are.
        (SAVED_PROMPTS, [], SAVED_PROMPTS),
        (SAVED_PROMPTS, [{"type": "text", "content": "p"}], SAVED_PROMPTS),
    ],
)
def test_as_sent_edges(inputs: object, instructions: list[prompt.Part], sent: object) -> None:
    assert prompt.as_sent(inputs, instructions) == sent


@pytest.mark.parametrize(
    ("value", "parts"),
    [
        ('[{"type": "text", "content": "x"}]', [{"type": "text", "content": "x"}]),
        ("plain words", [{"type": "text", "content": "plain words"}]),
        ("[not json", [{"type": "text", "content": "[not json"}]),
        (
            [{"type": "text", "content": "x"}, "y", {"type": "image"}, 3],
            [{"type": "text", "content": "x"}, {"type": "text", "content": "y"}],
        ),
        ({"content": "z"}, [{"type": "text", "content": "z"}]),
        (42, []),
    ],
)
def test_instruction_parts_reads_every_shape_the_attribute_arrives_in(value: object, parts: list[prompt.Part]) -> None:
    assert prompt.instruction_parts(value) == parts


# -- upstream's external-trace status ----------------------------------------------------------


@pytest.mark.usefixtures("hooked")
def test_upstream_status_reports_a_local_only_run_as_not_collected(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    case = seed(sqlite_session_factory, "status-local")
    status = active_service().status(
        node_execution_id=None,
        tenant_id=TENANT,
        app_id=case.run.app_id,
        source_kind="message",
        source_id=case.run.source_id,
    )
    assert status.status == "not_collected"


@pytest.mark.usefixtures("hooked")
def test_upstream_status_of_an_external_run_is_untouched(sqlite_session_factory: sessionmaker[Session]) -> None:
    case = seed(sqlite_session_factory, "status-external", provider=True)
    status = active_service().status(
        node_execution_id=None,
        tenant_id=TENANT,
        app_id=case.run.app_id,
        source_kind="message",
        source_id=case.run.source_id,
    )
    assert status.status == "collecting"
    assert status.provider == "langfuse"


# -- lookup ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("hooked", "exports")
def test_lookup_walks_a_run_from_collecting_to_ready(sqlite_session_factory: sessionmaker[Session]) -> None:
    case = seed(sqlite_session_factory, "lookup")
    ask = partial(
        lookup.trace_for, tenant_id=TENANT, app_id=case.run.app_id, source_kind="message", source_id=case.run.source_id
    )

    assert ask() == {"status": "collecting", "reason": None, "trace": None}
    run_agent(case)
    active_service().deliver(case.run.id)

    answer = ask()
    assert answer["status"] == "ready"
    trace = answer["trace"]
    assert trace["summary"]["llm_calls"] == 2
    assert trace["summary"]["total_price"] == "0.003"
    assert trace["started_at"] == "1970-01-01T00:00:00Z"
    spans = {span["id"]: span for span in trace["spans"]}
    tool = spans["c" * 16]
    assert tool["kind"] == "tool"
    assert tool["status"] == "error"
    assert tool["start_offset_ms"] == 1500
    assert tool["duration_ms"] == 400
    assert tool["parent_id"] == "a" * 16


@pytest.mark.parametrize(
    ("stored", "shown"),
    [(Decimal("0E-7"), "0"), (Decimal("0.0018000"), "0.0018"), (Decimal("120.0000000"), "120"), (None, None)],
)
def test_prices_are_shown_as_plain_decimals(stored: Decimal | None, shown: str | None) -> None:
    row = stored_row("price", spans=[])
    row.total_price = stored
    assert lookup.serialize(lookup.Found("ready", trace=row))["trace"]["summary"]["total_price"] == shown


@pytest.mark.usefixtures("hooked")
def test_lookup_of_an_uncollected_source(
    sqlite_session_factory: sessionmaker[Session], config_overrides: Callable[..., None]
) -> None:
    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    case = seed(sqlite_session_factory, "lookup-off")
    with sqlite_session_factory() as session:
        found = lookup.find(
            session, tenant_id=TENANT, app_id=case.run.app_id, source_kind="message", source_id=case.run.source_id
        )
    assert found.state == "not_collected"


@pytest.mark.usefixtures("hooked")
def test_lookup_reports_why_a_run_was_not_kept(sqlite_session_factory: sessionmaker[Session]) -> None:
    case = seed(sqlite_session_factory, "lookup-failed")
    with sqlite_session_factory.begin() as session:
        stored = session.get(ApplicationTraceRun, case.run.id)
        assert stored is not None
        stored.state = "failed"
        stored.error_code = "agent_trace_collection_incomplete"
    with sqlite_session_factory() as session:
        found = lookup.find(
            session, tenant_id=TENANT, app_id=case.run.app_id, source_kind="message", source_id=case.run.source_id
        )
    assert (found.state, found.reason) == ("unavailable", "agent_trace_collection_incomplete")


@pytest.mark.usefixtures("hooked")
def test_lookup_refuses_a_source_of_another_app(sqlite_session_factory: sessionmaker[Session]) -> None:
    case = seed(sqlite_session_factory, "lookup-owner")
    other = seed(sqlite_session_factory, "lookup-other")
    with sqlite_session_factory() as session, pytest.raises(TraceCollectionNotFoundError) as raised:
        lookup.find(
            session, tenant_id=TENANT, app_id=other.run.app_id, source_kind="message", source_id=case.run.source_id
        )
    assert raised.value.code == "tracing_source_not_found"


def test_focus_is_the_span_of_the_node_execution() -> None:
    row = stored_row("focus", spans=[{"id": "x", "metadata": {"node_execution_id": "node-1"}}])
    assert lookup._focus(row, "node-1") == "x"
    assert lookup._focus(row, "node-2") is None
    assert lookup._focus(row, None) is None


# -- retention ---------------------------------------------------------------------------------


def test_purge_drops_old_traces_and_strips_content_past_its_own_retention(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    now = naive_utc_now()
    with sqlite_session_factory.begin() as session:
        for name, age, captured in (("old", 200, True), ("middle", 40, True), ("fresh", 1, True), ("plain", 40, False)):
            session.add(
                stored_row(
                    identifier(f"purge-{name}"),
                    content_captured=captured,
                    error="boom" if captured else None,
                    spans=[{"id": "s", "inputs": "private", "outputs": "private", "error": "private"}],
                    created_at=now - timedelta(days=age),
                )
            )
    assert store.purge(sqlite_session_factory, retention_days=180, content_retention_days=30, now=now) == (1, 1)
    with sqlite_session_factory() as session:
        rows = {row.id: row for row in session.scalars(select(AgentTrace))}
    assert identifier("purge-old") not in rows
    middle = rows[identifier("purge-middle")]
    assert middle.content_captured is False
    assert middle.error == store.CONTENT_EXPIRED_ERROR
    assert middle.spans == [{"id": "s", "inputs": None, "outputs": None, "error": store.CONTENT_EXPIRED_ERROR}]
    assert rows[identifier("purge-fresh")].spans[0]["inputs"] == "private"


def test_zero_retention_keeps_everything(sqlite_session_factory: sessionmaker[Session]) -> None:
    with sqlite_session_factory.begin() as session:
        session.add(stored_row("ancient", spans=[], created_at=naive_utc_now() - timedelta(days=3650)))
    assert store.purge(sqlite_session_factory, retention_days=0, content_retention_days=0) == (0, 0)


# -- content window ----------------------------------------------------------------------------


def test_content_window_opens_for_a_bounded_time_and_closes(redis: FakeRedis) -> None:
    window = content_window.open_window(TENANT, "app", account_id="account-1", hours=3)
    key = next(iter(redis.values))
    assert redis.ttl[key] == 3 * 3600
    assert content_window.is_open(TENANT, "app")
    current = content_window.current(TENANT, "app")
    assert current == window
    assert current is not None
    assert current.opened_by == "account-1"
    content_window.close_window(TENANT, "app")
    assert content_window.is_open(TENANT, "app") is False


@pytest.mark.usefixtures("redis")
@pytest.mark.parametrize("hours", [0, 25])
def test_content_window_refuses_out_of_range_hours(hours: int) -> None:
    with pytest.raises(ValueError, match="hours must be between"):
        content_window.open_window(TENANT, "app", account_id="a", hours=hours)


def test_garbage_in_redis_reads_as_closed(redis: FakeRedis) -> None:
    redis.values[content_window._key(TENANT, "app")] = "not json"
    assert content_window.is_open(TENANT, "app") is False


# -- switches and endpoints --------------------------------------------------------------------


class _Settings(StaffOSGovernanceConfig, StaffOSEnterpriseModeConfig):
    pass


@pytest.mark.parametrize(
    ("mode", "explicit", "expected"), [(True, None, True), (False, None, False), (True, False, False)]
)
def test_local_traces_follow_the_enterprise_mode(
    monkeypatch: pytest.MonkeyPatch, mode: bool, explicit: bool | None, expected: bool
) -> None:
    for name in ("STAFFOS_ENTERPRISE_MODE", "ENTERPRISE_MODE", "STAFFOS_AGENT_TRACE_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    if explicit is None:
        settings = _Settings(_env_file=None, STAFFOS_ENTERPRISE_MODE=mode)  # type: ignore[call-arg]
    else:
        settings = _Settings(  # type: ignore[call-arg]
            _env_file=None, STAFFOS_ENTERPRISE_MODE=mode, STAFFOS_AGENT_TRACE_ENABLED=explicit
        )
    assert settings.STAFFOS_AGENT_TRACE_ENABLED is expected
    assert settings.STAFFOS_AGENT_TRACE_CAPTURE_CONTENT is False


def test_endpoints_answer_disabled_while_the_switch_is_off(config_overrides: Callable[..., None]) -> None:
    from controllers.staffos import agent_traces_api

    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=False)
    assert agent_traces_api._guarded(lambda: ({}, 200)) == agent_traces_api._DISABLED


def test_endpoints_turn_a_foreign_source_into_its_status(config_overrides: Callable[..., None]) -> None:
    from controllers.staffos import agent_traces_api

    config_overrides(STAFFOS_AGENT_TRACE_ENABLED=True)

    def foreign() -> agent_traces_api.Reply:
        raise TraceCollectionNotFoundError("tracing_source_not_found")

    body, status = agent_traces_api._guarded(foreign)
    assert (body["code"], status) == ("tracing_source_not_found", 404)
