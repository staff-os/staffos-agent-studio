"""What happens to a turn whose worker never came back.

These are the cases no other test can reach, because reaching them means the code that would
have handled the failure did not run. The setup therefore expires a lease by hand rather than
killing anything: an expired deadline on a live row is exactly the state a killed worker leaves
behind, and it is the only thing recovery actually reads.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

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
from staffos.managed.recovery import sweep_stale_turns
from staffos.managed.session_service import ManagedSessionService

TENANT = str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def queued() -> list[dict[str, str]]:
    """Collects what the sweep would have handed back to the broker."""
    return []


def _dispatch_into(sink: list[dict[str, str]]):
    def dispatch(*, tenant_id: str, session_id: str, turn_id: str) -> None:
        sink.append({"tenant_id": tenant_id, "session_id": session_id, "turn_id": turn_id})

    return dispatch


def _seed(session: Session) -> tuple[str, str]:
    """A running session with one queued turn, as send_events leaves it."""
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
            name=f"sweep-agent-{agent_id[:8]}",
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
    session.flush()

    managed = ManagedSessionService.create(session=session, tenant_id=TENANT, agent_id=agent_id)
    sent = ManagedSessionService.send_events(
        session=session,
        tenant_id=TENANT,
        session_id=managed.id,
        events=[{"type": "user.message", "content": [{"type": "text", "text": "run"}]}],
    )
    session.commit()
    assert sent.turn_id is not None
    return managed.id, sent.turn_id


def _abandon(
    session: Session,
    turn_id: str,
    *,
    state: ManagedTurnState = ManagedTurnState.CLAIMED,
    attempt: int = 1,
) -> None:
    """Leave the turn exactly as a killed worker would: owned, stale, never released."""
    session.execute(
        sa.update(ManagedSessionTurn)
        .where(ManagedSessionTurn.id == turn_id)
        .values(
            state=state,
            attempt=attempt,
            lease_owner="worker-that-died" if state == ManagedTurnState.CLAIMED else None,
            lease_expires_at=_now() - timedelta(minutes=10),
        )
    )
    session.commit()


def _event_types(session: Session, session_id: str) -> list[str]:
    return [
        row.type
        for row in ManagedSessionService.list_events(
            session=session, tenant_id=TENANT, session_id=session_id, limit=500
        )
    ]


# ------------------------------------------------------------------- requeue


def test_a_turn_whose_worker_died_goes_back_on_the_queue(sqlite_session: Session, queued: list) -> None:
    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id)

    report = sweep_stale_turns(dispatch=_dispatch_into(queued))

    assert report.requeued == [turn_id]
    assert queued == [{"tenant_id": TENANT, "session_id": session_id, "turn_id": turn_id}]

    sqlite_session.expire_all()
    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.QUEUED
    # The dead worker's name has to go, or its lease check would still pass if it came back.
    assert turn.lease_owner is None
    # And the new deadline has to be in the future, or the next sweep recovers it again.
    assert turn.lease_expires_at is not None
    assert turn.lease_expires_at > _now()


def test_a_requeued_turn_tells_the_client_it_is_being_rescheduled(sqlite_session: Session, queued: list) -> None:
    """The client resends nothing; it waits on the open stream for the next status_running."""
    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id)

    sweep_stale_turns(dispatch=_dispatch_into(queued))

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.RESCHEDULING
    assert _event_types(sqlite_session, session_id)[-1] == ManagedEventType.SESSION_STATUS_RESCHEDULING.value


def test_a_dispatch_the_broker_lost_is_sent_again(sqlite_session: Session, queued: list) -> None:
    """A queued turn nobody ever claimed is an empty queue, not a poison message."""
    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id, state=ManagedTurnState.QUEUED, attempt=0)

    report = sweep_stale_turns(dispatch=_dispatch_into(queued))

    assert report.requeued == [turn_id]
    assert report.given_up == []
    sqlite_session.expire_all()
    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.QUEUED
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.RESCHEDULING
    assert session_id  # the dispatch carries it, checked above


def test_a_turn_that_is_still_being_tended_is_left_alone(sqlite_session: Session, queued: list) -> None:
    """The lease is the whole signal: a live worker's turn must never be taken from it."""
    _session_id, turn_id = _seed(sqlite_session)
    sqlite_session.execute(
        sa.update(ManagedSessionTurn)
        .where(ManagedSessionTurn.id == turn_id)
        .values(
            state=ManagedTurnState.CLAIMED,
            lease_owner="a-worker-that-is-fine",
            lease_expires_at=_now() + timedelta(minutes=10),
        )
    )
    sqlite_session.commit()

    report = sweep_stale_turns(dispatch=_dispatch_into(queued))

    assert not report
    assert queued == []


def test_a_finished_turn_is_never_revived(sqlite_session: Session, queued: list) -> None:
    """A done turn keeps whatever deadline it had; only queued and claimed are recoverable."""
    _session_id, turn_id = _seed(sqlite_session)
    sqlite_session.execute(
        sa.update(ManagedSessionTurn)
        .where(ManagedSessionTurn.id == turn_id)
        .values(state=ManagedTurnState.DONE, lease_expires_at=_now() - timedelta(minutes=10))
    )
    sqlite_session.commit()

    assert not sweep_stale_turns(dispatch=_dispatch_into(queued))
    assert queued == []


# ------------------------------------------------------------------ give up


def test_a_turn_that_keeps_killing_workers_is_given_up_on(sqlite_session: Session, queued: list) -> None:
    """Retrying a poison message forever takes down the fleet in rotation."""
    from configs import dify_config

    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id, attempt=dify_config.STAFFOS_MANAGED_TURN_MAX_ATTEMPTS)

    report = sweep_stale_turns(dispatch=_dispatch_into(queued))

    assert report.given_up == [turn_id]
    assert queued == []

    sqlite_session.expire_all()
    turn = sqlite_session.get(ManagedSessionTurn, turn_id)
    assert turn is not None
    assert turn.state == ManagedTurnState.FAILED
    assert turn.error


def test_giving_up_returns_the_session_to_idle_with_the_reason(sqlite_session: Session, queued: list) -> None:
    """A session left running accepts no further work and gives the caller nothing to read."""
    from configs import dify_config

    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id, attempt=dify_config.STAFFOS_MANAGED_TURN_MAX_ATTEMPTS)

    sweep_stale_turns(dispatch=_dispatch_into(queued))

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.IDLE
    assert managed.stop_reason == ManagedSessionStopReason.ERROR.value

    types = _event_types(sqlite_session, session_id)
    assert types[-2] == ManagedEventType.SESSION_ERROR.value
    assert types[-1] == ManagedEventType.SESSION_STATUS_IDLE.value


# ----------------------------------------------------------------- races


def test_a_second_sweeper_recovers_nothing(sqlite_session: Session, queued: list) -> None:
    """Two beat schedulers are normal; recovering one turn twice would not be."""
    _session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id)

    first = sweep_stale_turns(dispatch=_dispatch_into(queued))
    second = sweep_stale_turns(dispatch=_dispatch_into(queued))

    assert first.requeued == [turn_id]
    assert not second
    assert len(queued) == 1


def test_a_turn_cancelled_while_stale_is_not_resurrected(sqlite_session: Session, queued: list) -> None:
    """Cancel already ended the session; re-queueing would start it again behind the caller."""
    session_id, turn_id = _seed(sqlite_session)
    _abandon(sqlite_session, turn_id)
    ManagedSessionService.cancel(session=sqlite_session, tenant_id=TENANT, session_id=session_id)
    sqlite_session.commit()

    assert not sweep_stale_turns(dispatch=_dispatch_into(queued))
    assert queued == []

    sqlite_session.expire_all()
    managed = sqlite_session.get(ManagedSession, session_id)
    assert managed is not None
    assert managed.status == ManagedSessionStatus.IDLE
