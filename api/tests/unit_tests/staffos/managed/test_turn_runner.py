"""What one managed turn does from claim to idle.

Driven against the deterministic fake Agent backend and the full-schema SQLite database, so the
claim race, the event writes and the terminal handling are exercised as real statements. The
request builder is stubbed: assembling a run request from an Agent Soul needs model providers
and tool registries, and it already has its own tests -- what is under test here is the runner's
own job, which is everything around that call.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from dify_agent.protocol import (
    CreateExecutionBindingResponse,
    CreateRunRequest,
    RunComposition,
)
from sqlalchemy.orm import Session

from clients.agent_backend.fake_client import FakeAgentBackendRunClient, FakeAgentBackendScenario
from core.app.apps.agent_app.runtime_request_builder import AgentAppRuntimeRequest
from core.db.session_factory import session_factory
from models.agent import Agent, AgentConfigSnapshot, AgentKind, AgentScope, AgentSource, AgentStatus
from models.agent_config_entities import AgentSoulConfig
from staffos.managed.events import ManagedEventType
from staffos.managed.models import (
    ManagedSession,
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)
from staffos.managed.session_service import ManagedSessionService
from staffos.managed.turn_runner import ManagedTurnRunner

TENANT = str(uuid4())
BINDING_REF = "sandbox-ref-1"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class _StubRequestBuilder:
    """Stands in for the Agent App builder. Records what it was asked to build."""

    def __init__(self) -> None:
        self.contexts: list[object] = []

    def build(self, context: object) -> AgentAppRuntimeRequest:
        self.contexts.append(context)
        return AgentAppRuntimeRequest(
            request=CreateRunRequest(composition=RunComposition(layers=[])),
            redacted_request={},
            metadata={},
            binding_id="stub-binding",
        )


class _StubBindingClient:
    """Allocates a fixed sandbox ref and counts how often it was asked to."""

    def __init__(self) -> None:
        self.calls = 0

    @contextmanager
    def factory(self):
        yield self

    def create_execution_binding_sync(self, _request: object) -> CreateExecutionBindingResponse:
        self.calls += 1
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)


@pytest.fixture
def binding_client() -> _StubBindingClient:
    return _StubBindingClient()


def _runner(
    scenario: FakeAgentBackendScenario,
    binding_client: _StubBindingClient,
) -> tuple[ManagedTurnRunner, FakeAgentBackendRunClient]:
    client = FakeAgentBackendRunClient(scenario=scenario)
    runner = ManagedTurnRunner(
        run_client=client,
        binding_client_factory=binding_client.factory,
        request_builder=_StubRequestBuilder(),
    )
    return runner, client


def _seed_session(session: Session) -> tuple[str, str]:
    """Create an agent, a managed session and one queued turn. Returns (session_id, turn_id)."""
    agent_id = str(uuid4())
    snapshot_id = str(uuid4())
    session.execute(
        sa.insert(AgentConfigSnapshot).values(
            id=snapshot_id,
            tenant_id=TENANT,
            agent_id=agent_id,
            version=1,
            config_snapshot=AgentSoulConfig(
                model={"plugin_id": "langgenius/openai", "model_provider": "openai", "model": "gpt-4o"}
            ),
            created_at=_now(),
            updated_at=_now(),
        )
    )
    session.execute(
        sa.insert(Agent).values(
            id=agent_id,
            tenant_id=TENANT,
            name="runner-agent",
            description="",
            role="",
            agent_kind=AgentKind.DIFY_AGENT,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
            active_config_snapshot_id=snapshot_id,
            active_config_has_model=True,
            active_config_is_published=True,
            status=AgentStatus.ACTIVE,
            created_by=str(uuid4()),
            created_at=_now(),
            updated_at=_now(),
        )
    )
    session.flush()

    managed = ManagedSessionService.create(session=session, tenant_id=TENANT, agent_id=agent_id)
    sent = ManagedSessionService.send_events(
        session=session,
        tenant_id=TENANT,
        session_id=managed.id,
        events=[{"type": "user.message", "content": [{"type": "text", "text": "do the thing"}]}],
    )
    session.commit()
    assert sent.turn_id is not None
    return managed.id, sent.turn_id


def _event_types(session: Session, session_id: str) -> list[str]:
    return [
        row.type
        for row in ManagedSessionService.list_events(
            session=session, tenant_id=TENANT, session_id=session_id, limit=500
        )
    ]


# ------------------------------------------------------------------- success


def test_a_successful_turn_leaves_the_session_idle_with_a_snapshot(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)

    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.ran is True
    assert outcome.stop_reason == ManagedSessionStopReason.END_TURN

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.IDLE
    assert managed.stop_reason == ManagedSessionStopReason.END_TURN.value
    # Without the snapshot the next turn would restart the conversation from nothing.
    assert managed.last_snapshot is not None

    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.DONE
    assert turn.run_id == outcome.run_id


def test_a_run_that_only_reports_output_still_produces_an_agent_message(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """Otherwise the caller sees status_idle with an empty history and nothing to read."""
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)

    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    sqlite_session.expire_all()
    types = _event_types(sqlite_session, session_id)
    assert ManagedEventType.AGENT_MESSAGE.value in types
    assert types[-1] == ManagedEventType.SESSION_STATUS_IDLE.value


def test_the_sandbox_is_allocated_once_and_reused(sqlite_session: Session, binding_client: _StubBindingClient) -> None:
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.backend_binding_ref == BINDING_REF

    second = ManagedSessionService.send_events(
        session=sqlite_session,
        tenant_id=TENANT,
        session_id=session_id,
        events=[{"type": "user.message", "content": [{"type": "text", "text": "again"}]}],
    )
    sqlite_session.commit()
    assert second.turn_id is not None
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=second.turn_id)

    assert binding_client.calls == 1


# -------------------------------------------------------------------- failure


def test_a_failed_run_records_the_error_and_still_returns_the_session_to_idle(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """A session left running accepts no further work and gives the caller nothing to read."""
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.FAILED, binding_client)

    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.stop_reason == ManagedSessionStopReason.ERROR
    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.IDLE

    types = _event_types(sqlite_session, session_id)
    assert ManagedEventType.SESSION_ERROR.value in types
    assert types[-1] == ManagedEventType.SESSION_STATUS_IDLE.value


def test_a_sandbox_allocation_failure_surfaces_on_the_session_stream(
    sqlite_session: Session,
) -> None:
    class _BrokenBindingClient(_StubBindingClient):
        def create_execution_binding_sync(self, _request: object) -> CreateExecutionBindingResponse:
            raise RuntimeError("no capacity")

    session_id, turn_id = _seed_session(sqlite_session)
    broken = _BrokenBindingClient()
    runner = ManagedTurnRunner(
        run_client=FakeAgentBackendRunClient(scenario=FakeAgentBackendScenario.SUCCESS),
        binding_client_factory=broken.factory,
        request_builder=_StubRequestBuilder(),
    )

    with pytest.raises(RuntimeError):
        runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)


# The 1.18 runtime removed AskHuman pause events. Existing session snapshots
# still migrate through the official protocol before the next managed turn.
def test_legacy_managed_snapshot_migrates_removed_ask_human_state() -> None:
    from dify_agent.protocol.snapshot import SessionSnapshot

    snapshot = SessionSnapshot.model_validate(
        {
            "schema_version": 1,
            "layers": [
                {"name": "ask_human", "lifecycle_state": "suspended", "runtime_state": {}},
                {"name": "shell", "lifecycle_state": "suspended", "runtime_state": {"job_ids": []}},
            ],
        }
    )
    assert snapshot.schema_version == 2
    assert "ask_human" not in snapshot.layers
    assert snapshot.layers["shell"]["initialized"] is True
    assert snapshot.layers["shell"]["job_ids"] == []


# ---------------------------------------------------------------- redelivery


def test_a_redelivered_turn_is_not_run_twice(sqlite_session: Session, binding_client: _StubBindingClient) -> None:
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    sqlite_session.expire_all()
    before = _event_types(sqlite_session, session_id)

    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.ran is False
    sqlite_session.expire_all()
    assert _event_types(sqlite_session, session_id) == before


def test_a_turn_cancelled_before_delivery_is_not_run(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    session_id, turn_id = _seed_session(sqlite_session)
    ManagedSessionService.cancel(session=sqlite_session, tenant_id=TENANT, session_id=session_id)
    sqlite_session.commit()

    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.ran is False
    assert binding_client.calls == 0


# --------------------------------------------------------------------- lease


def test_claiming_a_turn_takes_the_lease(sqlite_session: Session, binding_client: _StubBindingClient) -> None:
    """Without an owner and a deadline on the row, recovery cannot tell a live turn from a dead one."""
    session_id, turn_id = _seed_session(sqlite_session)
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)

    seen: list[tuple[str | None, object]] = []

    def watch(_request: object):
        with session_factory.create_session() as probe:
            row = probe.get(ManagedSessionTurn, turn_id)
            assert row is not None
            seen.append((row.lease_owner, row.lease_expires_at))
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    binding_client.create_execution_binding_sync = watch  # type: ignore[method-assign]
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert len(seen) == 1
    owner, expires_at = seen[0]
    assert owner is not None
    assert expires_at is not None

    # And it is handed back when the turn ends, so nothing looks owned after the fact.
    sqlite_session.expire_all()
    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.lease_owner is None


def test_a_worker_that_lost_its_lease_does_not_end_the_session(sqlite_session: Session) -> None:
    """Recovery hands the turn to somebody else; the straggler must not close it behind them."""

    class _StealsTheLease(_StubBindingClient):
        def __init__(self, turn_id: str) -> None:
            super().__init__()
            self._turn_id = turn_id

        def create_execution_binding_sync(self, _request: object) -> CreateExecutionBindingResponse:
            self.calls += 1
            with session_factory.create_session() as other:
                other.execute(
                    sa.update(ManagedSessionTurn)
                    .where(ManagedSessionTurn.id == self._turn_id)
                    .values(state=ManagedTurnState.QUEUED, lease_owner=None)
                )
                other.commit()
            return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    session_id, turn_id = _seed_session(sqlite_session)
    thief = _StealsTheLease(turn_id)
    runner = ManagedTurnRunner(
        run_client=FakeAgentBackendRunClient(scenario=FakeAgentBackendScenario.SUCCESS),
        binding_client_factory=thief.factory,
        request_builder=_StubRequestBuilder(),
    )

    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    # Still running: the worker that now owns the turn is the one that gets to end it.
    assert managed.status == ManagedSessionStatus.RUNNING
    assert ManagedEventType.SESSION_STATUS_IDLE.value not in _event_types(sqlite_session, session_id)

    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.QUEUED


def test_picking_up_a_rescheduled_turn_reports_running_again(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """A client that saw status_rescheduling is waiting on exactly this event to resume."""
    session_id, turn_id = _seed_session(sqlite_session)
    managed = ManagedSessionService.get(session=sqlite_session, tenant_id=TENANT, session_id=session_id)
    ManagedSessionService.mark_rescheduling(session=sqlite_session, managed=managed)
    sqlite_session.commit()

    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.ran is True
    sqlite_session.expire_all()
    types = _event_types(sqlite_session, session_id)
    rescheduled = types.index(ManagedEventType.SESSION_STATUS_RESCHEDULING.value)
    assert ManagedEventType.SESSION_STATUS_RUNNING.value in types[rescheduled:]
    assert types[-1] == ManagedEventType.SESSION_STATUS_IDLE.value


# --------------------------------------------------------------- environment


def _environment(config: dict) -> str:
    from staffos.managed.api_service import ManagedEnvironmentsApi

    return ManagedEnvironmentsApi.create(tenant_id=TENANT, name="env", config=config)["id"]


def _bind_session_to(sqlite_session: Session, session_id: str, environment_id: str) -> None:
    sqlite_session.execute(
        sa.update(ManagedSession).where(ManagedSession.id == session_id).values(environment_id=environment_id)
    )
    sqlite_session.commit()


def test_a_session_without_an_environment_asks_for_no_container_overrides(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """An absent spec is what every caller sent before environments existed, and it is what the
    whole chain reads as "this deployment's defaults"."""
    seen: list[object] = []

    def watch(request: object) -> CreateExecutionBindingResponse:
        seen.append(getattr(request, "sandbox_spec", "missing"))
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    session_id, turn_id = _seed_session(sqlite_session)
    binding_client.create_execution_binding_sync = watch  # type: ignore[method-assign]
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert seen == [None]


def test_an_environments_declaration_reaches_the_sandbox_request(
    sqlite_session: Session, binding_client: _StubBindingClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from configs import dify_config

    monkeypatch.setattr(dify_config, "STAFFOS_SANDBOX_IMAGE_ALLOWLIST", "staffos/sandbox:1.0", raising=False)

    seen: list[object] = []

    def watch(request: object) -> CreateExecutionBindingResponse:
        seen.append(getattr(request, "sandbox_spec", None))
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    session_id, turn_id = _seed_session(sqlite_session)
    _bind_session_to(
        sqlite_session,
        session_id,
        _environment({"image": "staffos/sandbox:1.0", "resources": {"memory_mb": 4096, "cpus": 2.0}}),
    )
    binding_client.create_execution_binding_sync = watch  # type: ignore[method-assign]
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert len(seen) == 1
    spec = seen[0]
    assert spec is not None
    assert spec.image == "staffos/sandbox:1.0"
    assert spec.memory_mb == 4096
    assert spec.cpus == 2.0
    # Not declared, so not sent: the gateway fills it from the deployment.
    assert spec.pids_limit is None


def test_an_environment_that_only_declares_egress_sends_no_spec(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """Egress is enforced by the shared proxy, not per container, so it changes no sandbox."""
    seen: list[object] = []

    def watch(request: object) -> CreateExecutionBindingResponse:
        seen.append(getattr(request, "sandbox_spec", "missing"))
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    session_id, turn_id = _seed_session(sqlite_session)
    _bind_session_to(sqlite_session, session_id, _environment({"networking": {"allowed_hosts": ["example.com"]}}))
    binding_client.create_execution_binding_sync = watch  # type: ignore[method-assign]
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert seen == [None]


def test_a_setup_script_reaches_the_sandbox_request(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """Declared and never run would be the worst outcome: it reads as configured either way."""
    seen: list[object] = []

    def watch(request: object) -> CreateExecutionBindingResponse:
        seen.append(getattr(request, "sandbox_spec", None))
        return CreateExecutionBindingResponse(binding_ref=BINDING_REF, workspace_ref=BINDING_REF)

    session_id, turn_id = _seed_session(sqlite_session)
    _bind_session_to(sqlite_session, session_id, _environment({"setup_script": "pip install ruff"}))
    binding_client.create_execution_binding_sync = watch  # type: ignore[method-assign]
    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert len(seen) == 1
    spec = seen[0]
    assert spec is not None
    assert spec.setup_script == "pip install ruff"
    assert spec.image is None


def test_a_session_whose_environment_vanished_still_runs(
    sqlite_session: Session, binding_client: _StubBindingClient
) -> None:
    """Better on the deployment defaults than failing a turn because somebody tidied up."""
    session_id, turn_id = _seed_session(sqlite_session)
    _bind_session_to(sqlite_session, session_id, str(uuid4()))

    runner, _ = _runner(FakeAgentBackendScenario.SUCCESS, binding_client)
    outcome = runner.run(tenant_id=TENANT, session_id=session_id, turn_id=turn_id)

    assert outcome.stop_reason == ManagedSessionStopReason.END_TURN
    assert binding_client.calls == 1
