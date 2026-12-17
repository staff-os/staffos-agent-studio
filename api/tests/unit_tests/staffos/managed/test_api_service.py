"""The transaction and streaming boundary the controllers sit on.

Two things here carry real risk and are what these tests are for: a turn dispatched before its
transaction commits (a worker would claim a session that does not exist yet), and a stream that
either ends early or never ends. Everything else in this layer is serialization.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.agent import Agent, AgentConfigSnapshot, AgentKind, AgentScope, AgentSource, AgentStatus
from models.agent_config_entities import AgentSoulConfig
from staffos.managed.api_service import ManagedAgentsApi
from staffos.managed.errors import EventTypeNotAcceptedError, SessionBusyError, SessionNotFoundError
from staffos.managed.events import ManagedEventType
from staffos.managed.models import ManagedSessionStatus, ManagedSessionStopReason
from staffos.managed.session_service import ManagedSessionService

TENANT = str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Capture queue dispatches, and record whether the row was visible when each happened.

    Patching where the name is *used* rather than where it is defined is deliberate: the module
    under test imported it at import time, so patching ``tasks.dispatch_turn`` would leave the
    bound reference untouched and the test would pass while the real call still fired.
    """
    calls: list[dict[str, str]] = []

    def fake_dispatch(*, tenant_id: str, session_id: str, turn_id: str) -> None:
        from core.db.session_factory import session_factory
        from staffos.managed.models import ManagedSessionTurn

        with session_factory.create_session() as probe:
            visible = probe.get(ManagedSessionTurn, turn_id) is not None
        calls.append({"tenant_id": tenant_id, "session_id": session_id, "turn_id": turn_id, "committed": visible})

    monkeypatch.setattr("staffos.managed.api_service.dispatch_turn", fake_dispatch)
    return calls


def _agent(session: Session) -> str:
    agent_id = str(uuid4())
    snapshot_id = str(uuid4())
    session.execute(
        sa.insert(AgentConfigSnapshot).values(
            id=snapshot_id,
            tenant_id=TENANT,
            agent_id=agent_id,
            version=1,
            config_snapshot=AgentSoulConfig(),
            created_at=_now(),
            updated_at=_now(),
        )
    )
    session.execute(
        sa.insert(Agent).values(
            id=agent_id,
            tenant_id=TENANT,
            name=f"api-agent-{agent_id[:8]}",
            description="",
            role="",
            agent_kind=AgentKind.DIFY_AGENT,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
            active_config_snapshot_id=snapshot_id,
            active_config_has_model=True,
            active_config_is_published=True,
            status=AgentStatus.ACTIVE,
            created_at=_now(),
            updated_at=_now(),
        )
    )
    session.commit()
    return agent_id


def _message(text: str) -> dict[str, object]:
    return {"type": "user.message", "content": [{"type": "text", "text": text}]}


# ------------------------------------------------------------------- dispatch


def test_a_turn_is_only_queued_after_its_transaction_commits(
    sqlite_session: Session, dispatched: list[dict[str, str]]
) -> None:
    """A worker that claims an uncommitted turn sees a session that does not exist."""
    agent_id = _agent(sqlite_session)

    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("start")])

    assert len(dispatched) == 1
    assert dispatched[0]["session_id"] == created["id"]
    assert dispatched[0]["committed"] is True


def test_creating_without_initial_events_queues_nothing(
    sqlite_session: Session, dispatched: list[dict[str, str]]
) -> None:
    agent_id = _agent(sqlite_session)

    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id)

    assert dispatched == []
    assert created["status"] == ManagedSessionStatus.IDLE.value


def test_a_rejected_initial_event_leaves_no_session_behind(
    sqlite_session: Session, dispatched: list[dict[str, str]]
) -> None:
    """All-or-nothing across both halves, so a caller never has to clean up a half-made session."""
    agent_id = _agent(sqlite_session)

    with pytest.raises(EventTypeNotAcceptedError):
        ManagedAgentsApi.create_session(
            tenant_id=TENANT,
            agent_id=agent_id,
            initial_events=[{"type": "agent.message", "content": []}],
        )

    assert dispatched == []
    assert ManagedAgentsApi.list_sessions(tenant_id=TENANT)["data"] == []


def test_sending_to_a_busy_session_does_not_queue_a_second_turn(
    sqlite_session: Session, dispatched: list[dict[str, str]]
) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("first")])

    with pytest.raises(SessionBusyError):
        ManagedAgentsApi.send_events(tenant_id=TENANT, session_id=created["id"], events=[_message("second")])

    assert len(dispatched) == 1


# -------------------------------------------------------------- serialization


@pytest.mark.usefixtures("dispatched")
def test_the_public_session_shape_never_carries_the_resume_snapshot(sqlite_session: Session) -> None:
    """``last_snapshot`` is an internal blob; leaking it would make it part of the contract."""
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id)

    assert "last_snapshot" not in created
    assert created["object"] == "session"
    assert created["agent"]["id"] == agent_id


@pytest.mark.usefixtures("dispatched")
def test_listing_reports_a_cursor_only_when_the_page_filled(sqlite_session: Session) -> None:
    """An absent cursor is how a client knows to stop without one more empty request."""
    agent_id = _agent(sqlite_session)
    for _ in range(3):
        ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id)

    full = ManagedAgentsApi.list_sessions(tenant_id=TENANT, limit=2)
    assert len(full["data"]) == 2
    assert full["next_cursor"] == full["data"][-1]["id"]

    tail = ManagedAgentsApi.list_sessions(tenant_id=TENANT, limit=2, after=full["next_cursor"])
    assert len(tail["data"]) == 1
    assert tail["next_cursor"] is None


def test_reading_another_tenants_session_is_a_404(sqlite_session: Session) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(SessionNotFoundError):
        ManagedAgentsApi.get_session(tenant_id=str(uuid4()), session_id=created["id"])


# --------------------------------------------------------------------- cancel


@pytest.mark.usefixtures("dispatched")
def test_cancel_reports_202_while_running_and_200_when_idle(sqlite_session: Session) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("go")])

    payload, status = ManagedAgentsApi.cancel_session(tenant_id=TENANT, session_id=created["id"])
    assert status == 202
    assert payload["status"] == "canceling"

    repeat, repeat_status = ManagedAgentsApi.cancel_session(tenant_id=TENANT, session_id=created["id"])
    assert repeat_status == 200
    assert repeat["status"] == ManagedSessionStatus.IDLE.value


# --------------------------------------------------------------------- stream


def _finish(session: Session, session_id: str, *, text: str = "done") -> None:
    """Close a session the way a finished turn would, so a stream over it can end."""
    managed = ManagedSessionService.get(session=session, tenant_id=TENANT, session_id=session_id)
    ManagedSessionService.append_event(
        session=session,
        managed=managed,
        event_type=ManagedEventType.AGENT_MESSAGE,
        data={"content": [{"type": "text", "text": text}]},
    )
    ManagedSessionService.mark_idle(session=session, managed=managed, stop_reason=ManagedSessionStopReason.END_TURN)
    session.commit()


@pytest.mark.usefixtures("dispatched")
def test_a_stream_over_a_finished_session_replays_and_ends(sqlite_session: Session) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("go")])
    _finish(sqlite_session, created["id"])

    streamed = list(ManagedAgentsApi.iter_events(tenant_id=TENANT, session_id=created["id"], sleep=lambda _: None))

    assert [event["type"] for event in streamed] == [
        ManagedEventType.USER_MESSAGE.value,
        ManagedEventType.SESSION_STATUS_RUNNING.value,
        ManagedEventType.AGENT_MESSAGE.value,
        ManagedEventType.SESSION_STATUS_IDLE.value,
    ]
    assert [event["seq"] for event in streamed] == [1, 2, 3, 4]


@pytest.mark.usefixtures("dispatched")
def test_a_stream_resumes_from_a_cursor(sqlite_session: Session) -> None:
    """The dropped-connection path: the client passes the last seq it saw and gets the rest."""
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("go")])
    _finish(sqlite_session, created["id"])

    resumed = list(
        ManagedAgentsApi.iter_events(tenant_id=TENANT, session_id=created["id"], after=2, sleep=lambda _: None)
    )

    assert [event["seq"] for event in resumed] == [3, 4]


@pytest.mark.usefixtures("dispatched")
def test_a_stream_over_a_silent_running_session_gives_up_on_its_own(sqlite_session: Session) -> None:
    """Otherwise a worker that died mid-turn holds the connection open forever."""
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("go")])

    slept: list[float] = []
    streamed = list(
        ManagedAgentsApi.iter_events(
            tenant_id=TENANT,
            session_id=created["id"],
            after=2,
            idle_timeout_seconds=0,
            sleep=slept.append,
        )
    )

    assert streamed == []
    assert slept == []


@pytest.mark.usefixtures("dispatched")
def test_a_stream_does_not_end_on_the_status_event_alone(sqlite_session: Session) -> None:
    """Events written after the status event in the same transaction must still be delivered."""
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, initial_events=[_message("go")])
    managed = ManagedSessionService.get(session=sqlite_session, tenant_id=TENANT, session_id=created["id"])
    ManagedSessionService.mark_idle(
        session=sqlite_session, managed=managed, stop_reason=ManagedSessionStopReason.END_TURN
    )
    ManagedSessionService.append_event(
        session=sqlite_session,
        managed=managed,
        event_type=ManagedEventType.SESSION_USAGE,
        data={"usage": {"prompt_tokens": 1}, "budget": None},
    )
    sqlite_session.commit()

    streamed = list(ManagedAgentsApi.iter_events(tenant_id=TENANT, session_id=created["id"], sleep=lambda _: None))

    assert streamed[-1]["type"] == ManagedEventType.SESSION_USAGE.value
