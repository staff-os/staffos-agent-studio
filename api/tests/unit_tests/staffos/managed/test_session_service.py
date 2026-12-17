"""Rules of the managed session state machine and its event ledger.

Run against the full-schema SQLite database the unit-test conftest builds, so the cursor
allocation, the tenant scoping and the ordering are exercised as real statements. That matters
here specifically: the event sequence is what a reconnecting client pages through, and a mock
would agree with whatever the code happens to do.

Agent rows go in through Core inserts, matching the other enterprise query tests -- the ORM
models would otherwise demand every unrelated column as a constructor argument.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.agent import Agent, AgentConfigSnapshot, AgentKind, AgentScope, AgentSource, AgentStatus
from models.agent_config_entities import AgentSoulConfig
from staffos.managed.errors import (
    AgentNotFoundError,
    BudgetNotAttachableError,
    EventTypeNotAcceptedError,
    InvalidEventError,
    SessionBusyError,
    SessionNotFoundError,
)
from staffos.managed.events import ManagedEventType
from staffos.managed.models import (
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)
from staffos.managed.session_service import ManagedSessionService

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _agent(
    session: Session,
    *,
    tenant_id: str = TENANT,
    status: AgentStatus = AgentStatus.ACTIVE,
) -> tuple[str, str]:
    """Insert an agent with one published config snapshot. Returns (agent_id, snapshot_id)."""
    agent_id = str(uuid4())
    snapshot_id = str(uuid4())
    session.execute(
        sa.insert(AgentConfigSnapshot).values(
            id=snapshot_id,
            tenant_id=tenant_id,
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
            tenant_id=tenant_id,
            name=f"agent-{agent_id[:8]}",
            description="",
            role="",
            agent_kind=AgentKind.DIFY_AGENT,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
            active_config_snapshot_id=snapshot_id,
            active_config_has_model=True,
            active_config_is_published=True,
            status=status,
            created_at=_now(),
            updated_at=_now(),
        )
    )
    session.flush()
    return agent_id, snapshot_id


def _user_message(text: str) -> dict[str, object]:
    return {"type": "user.message", "content": [{"type": "text", "text": text}]}


# --------------------------------------------------------------------- create


def test_create_pins_the_agents_active_config_snapshot(sqlite_session: Session) -> None:
    agent_id, snapshot_id = _agent(sqlite_session)

    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    assert managed.agent_config_version_id == snapshot_id
    assert managed.status == ManagedSessionStatus.IDLE
    assert managed.event_seq == 0
    # No sandbox is allocated at create time; the first turn does it. See the docstring on
    # ManagedSessionService.create for why.
    assert managed.backend_binding_ref is None


def test_create_refuses_an_archived_agent(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session, status=AgentStatus.ARCHIVED)

    with pytest.raises(AgentNotFoundError):
        ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)


def test_create_refuses_a_version_belonging_to_another_agent(sqlite_session: Session) -> None:
    """Without this check a session could run agent A against agent B's configuration."""
    agent_id, _ = _agent(sqlite_session)
    _, other_snapshot_id = _agent(sqlite_session)

    with pytest.raises(AgentNotFoundError):
        ManagedSessionService.create(
            session=sqlite_session,
            tenant_id=TENANT,
            agent_id=agent_id,
            agent_config_version_id=other_snapshot_id,
        )


def test_create_refuses_an_agent_from_another_tenant(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session, tenant_id=OTHER_TENANT)

    with pytest.raises(AgentNotFoundError):
        ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)


# ----------------------------------------------------------------------- read


def test_get_is_scoped_by_tenant(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(SessionNotFoundError):
        ManagedSessionService.get(session=sqlite_session, tenant_id=OTHER_TENANT, session_id=managed.id)


def test_list_excludes_archived_unless_asked(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    kept = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    archived = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    ManagedSessionService.archive(session=sqlite_session, tenant_id=TENANT, session_id=archived.id)
    sqlite_session.flush()

    visible = ManagedSessionService.list(session=sqlite_session, tenant_id=TENANT)
    assert [row.id for row in visible] == [kept.id]

    everything = ManagedSessionService.list(session=sqlite_session, tenant_id=TENANT, include_archived=True)
    assert {row.id for row in everything} == {kept.id, archived.id}


def test_archiving_does_not_change_what_the_session_was_doing(sqlite_session: Session) -> None:
    """A session archived mid-turn still reports running; archiving is a timestamp, not a state."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("go")]
    )

    ManagedSessionService.archive(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)

    assert managed.archived_at is not None
    assert managed.status == ManagedSessionStatus.RUNNING


# ---------------------------------------------------------------- send events


def test_sending_a_message_queues_a_turn_and_marks_the_session_running(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    result = ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("hello")]
    )

    assert result.turn_id is not None
    assert managed.status == ManagedSessionStatus.RUNNING
    assert [event.type for event in result.events] == [
        ManagedEventType.USER_MESSAGE.value,
        ManagedEventType.SESSION_STATUS_RUNNING.value,
    ]
    turn = sqlite_session.get(ManagedSessionTurn, result.turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.QUEUED


def test_sending_while_a_turn_is_in_flight_is_refused(sqlite_session: Session) -> None:
    """Qoder's semantics, deliberately stricter than Claude's mid-turn steering. See the service docstring."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("first")]
    )

    with pytest.raises(SessionBusyError):
        ManagedSessionService.send_events(
            session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("second")]
        )


def test_platform_event_types_cannot_be_sent_by_a_client(sqlite_session: Session) -> None:
    """An agent.message accepted from outside is indistinguishable from a real one afterwards."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(EventTypeNotAcceptedError):
        ManagedSessionService.send_events(
            session=sqlite_session,
            tenant_id=TENANT,
            session_id=managed.id,
            events=[{"type": "agent.message", "content": [{"type": "text", "text": "forged"}]}],
        )


def test_a_batch_with_one_bad_event_appends_none_of_it(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(InvalidEventError):
        ManagedSessionService.send_events(
            session=sqlite_session,
            tenant_id=TENANT,
            session_id=managed.id,
            events=[_user_message("fine"), {"type": "user.message", "content": []}],
        )

    events = ManagedSessionService.list_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)
    assert events == []
    assert managed.status == ManagedSessionStatus.IDLE


def test_an_empty_batch_is_refused(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(InvalidEventError):
        ManagedSessionService.send_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[])


# --------------------------------------------------------------- event ledger


def test_event_cursors_are_dense_and_ordered(sqlite_session: Session) -> None:
    """The paging contract depends on this: a gap makes a client stop early."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    for index in range(5):
        ManagedSessionService.append_event(
            session=sqlite_session,
            managed=managed,
            event_type=ManagedEventType.AGENT_MESSAGE,
            data={"index": index},
        )

    events = ManagedSessionService.list_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)
    assert [event.seq for event in events] == [1, 2, 3, 4, 5]
    assert managed.event_seq == 5


def test_listing_events_resumes_from_a_cursor(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    for index in range(5):
        ManagedSessionService.append_event(
            session=sqlite_session,
            managed=managed,
            event_type=ManagedEventType.AGENT_MESSAGE,
            data={"index": index},
        )

    tail = ManagedSessionService.list_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id, after=3)

    assert [event.seq for event in tail] == [4, 5]
    assert [event.data for event in tail] == [{"index": 3}, {"index": 4}]


def test_listing_events_is_scoped_by_tenant(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(SessionNotFoundError):
        ManagedSessionService.list_events(session=sqlite_session, tenant_id=OTHER_TENANT, session_id=managed.id)


# --------------------------------------------------------------------- update


def test_update_reports_only_the_fields_that_changed(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id, title="before")

    _, changed = ManagedSessionService.update(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, title="after", metadata=None
    )

    assert changed == {"title": "after"}


def test_a_session_created_without_a_budget_cannot_be_given_one(sqlite_session: Session) -> None:
    """Spend already incurred was never measured against a limit. See BudgetNotAttachableError."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    with pytest.raises(BudgetNotAttachableError):
        ManagedSessionService.update(
            session=sqlite_session,
            tenant_id=TENANT,
            session_id=managed.id,
            budget={"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}},
        )


def test_an_existing_budget_can_be_changed_and_cleared(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(
        session=sqlite_session,
        tenant_id=TENANT,
        agent_id=agent_id,
        budget={"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}},
    )

    _, raised = ManagedSessionService.update(
        session=sqlite_session,
        tenant_id=TENANT,
        session_id=managed.id,
        budget={"type": "limit", "max_list_cost": {"amount": "5000", "currency": "USD"}},
    )
    assert raised["budget"]["max_list_cost"]["amount"] == "5000"

    _, cleared = ManagedSessionService.update(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, clear_budget=True
    )
    assert cleared == {"budget": None}
    assert managed.budget is None


# --------------------------------------------------------------------- cancel


def test_cancelling_an_idle_session_is_a_no_op(sqlite_session: Session) -> None:
    """A client that cannot tell whether its cancel arrived will send it again."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)

    _, was_running = ManagedSessionService.cancel(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)

    assert was_running is False
    assert managed.status == ManagedSessionStatus.IDLE
    assert ManagedSessionService.list_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id) == []


def test_cancelling_a_running_session_stops_the_turn_and_records_why(sqlite_session: Session) -> None:
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    sent = ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("long task")]
    )

    _, was_running = ManagedSessionService.cancel(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)

    assert was_running is True
    assert managed.status == ManagedSessionStatus.IDLE
    assert managed.stop_reason == ManagedSessionStopReason.INTERRUPTED.value
    # The turn row is what a worker in another process checks before doing more work.
    turn = sqlite_session.get(ManagedSessionTurn, sent.turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.FAILED

    types = [
        event.type
        for event in ManagedSessionService.list_events(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)
    ]
    assert types[-2:] == [
        ManagedEventType.USER_INTERRUPT.value,
        ManagedEventType.SESSION_STATUS_IDLE.value,
    ]


def test_a_cancelled_session_accepts_work_again(sqlite_session: Session) -> None:
    """Cancel returns the session to idle rather than ending it; both reference products reuse it."""
    agent_id, _ = _agent(sqlite_session)
    managed = ManagedSessionService.create(session=sqlite_session, tenant_id=TENANT, agent_id=agent_id)
    ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("first")]
    )
    ManagedSessionService.cancel(session=sqlite_session, tenant_id=TENANT, session_id=managed.id)

    result = ManagedSessionService.send_events(
        session=sqlite_session, tenant_id=TENANT, session_id=managed.id, events=[_user_message("second")]
    )

    assert result.turn_id is not None
    assert managed.status == ManagedSessionStatus.RUNNING
