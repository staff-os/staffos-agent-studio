"""Recover turns whose worker stopped tending them.

Everything else in this package handles failures the process can see: the backend returns an
error, the sandbox will not start, the run reports a failure. This module handles the failure
the process cannot see, because it is the process itself -- a worker killed mid-turn, a pod
evicted, a broker that dropped a message it had already acked. In every one of those the turn
row stays where it was and the session stays ``running`` forever, accepting no further work and
giving the caller nothing to read. That is the single worst state this surface can be left in,
and nothing inside the dead worker can get out of it.

**One column answers "is anybody tending this turn".** ``lease_expires_at`` is stamped when the
turn is queued and pushed forward by the worker that claimed it, so an expired deadline means
the same thing in both states: a ``queued`` turn nobody ever picked up, and a ``claimed`` turn
whose worker stopped renewing. Two failure modes, one query, one recovery path.

**Recovery re-queues rather than re-running in place.** The sweep never touches the agent; it
puts the turn back in the queue and lets a healthy worker claim it the normal way. That keeps
the claim the only place a turn transitions into ``claimed``, so the guarantee that at most one
worker owns a turn survives recovery instead of becoming a special case around it.

**Giving up is still an ending.** After ``STAFFOS_MANAGED_TURN_MAX_ATTEMPTS`` hand-offs the
turn is failed and the session returns to idle with a ``session.error``. A turn that keeps
killing its worker is more likely to be a poison message than bad luck, and retrying it forever
would take down workers in rotation while the caller waits on a stream that never ends.

The one case this deliberately does not give up on is a ``queued`` turn no worker has ever
claimed. That is not a poison message, it is an empty queue -- nobody is consuming
``STAFFOS_MANAGED_TURN_QUEUE`` -- and failing the session would report an agent error for what
is a deployment problem. It is re-dispatched every sweep, with a warning, and runs normally the
moment a worker comes back.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select, update

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now

from .events import ManagedEventType, session_error
from .models import (
    ManagedSession,
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)
from .session_service import ManagedSessionService

logger = logging.getLogger(__name__)

#: Bounds one sweep. A backlog larger than this is drained over the following runs rather than
#: in one long loop that holds a worker for minutes.
_SWEEP_LIMIT = 200


@dataclass(frozen=True, slots=True)
class SweepReport:
    """What one sweep did, for the log line and for tests."""

    requeued: list[str] = field(default_factory=list)
    given_up: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.requeued or self.given_up)


def sweep_stale_turns(
    *,
    now: datetime | None = None,
    limit: int = _SWEEP_LIMIT,
    dispatch: Callable[..., None] | None = None,
) -> SweepReport:
    """Re-queue or give up on every turn whose lease has expired.

    ``dispatch`` is injected so a test can assert what would have been queued without a broker.
    """
    from .tasks import dispatch_turn

    send = dispatch or dispatch_turn
    moment = now or naive_utc_now()
    lease = timedelta(seconds=dify_config.STAFFOS_MANAGED_TURN_LEASE_SECONDS)
    max_attempts = dify_config.STAFFOS_MANAGED_TURN_MAX_ATTEMPTS
    report = SweepReport()

    with session_factory.create_session() as session:
        stale = list(
            session.execute(
                select(
                    ManagedSessionTurn.id,
                    ManagedSessionTurn.tenant_id,
                    ManagedSessionTurn.session_id,
                    ManagedSessionTurn.state,
                    ManagedSessionTurn.attempt,
                )
                .where(
                    ManagedSessionTurn.state.in_((ManagedTurnState.QUEUED, ManagedTurnState.CLAIMED)),
                    ManagedSessionTurn.lease_expires_at.is_not(None),
                    ManagedSessionTurn.lease_expires_at < moment,
                )
                .order_by(ManagedSessionTurn.lease_expires_at.asc())
                .limit(limit)
            ).all()
        )

    # One transaction per turn, deliberately: a session that has been deleted underneath a turn
    # must not roll back the recovery of every other turn in the batch.
    for turn_id, tenant_id, session_id, state, attempt in stale:
        if state == ManagedTurnState.CLAIMED and attempt >= max_attempts:
            if _give_up(turn_id=turn_id, tenant_id=tenant_id, session_id=session_id, moment=moment, attempt=attempt):
                report.given_up.append(turn_id)
            continue

        if _requeue(
            turn_id=turn_id,
            tenant_id=tenant_id,
            session_id=session_id,
            state=state,
            moment=moment,
            lease=lease,
        ):
            report.requeued.append(turn_id)
            # After commit, for the same reason the API layer dispatches after commit: a worker
            # that claims a turn whose requeue is not visible yet finds it still ``claimed`` and
            # walks away, and the sweep has then spent a retry on nothing.
            send(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id)

    if report:
        logger.warning("managed turn sweep: re-queued %s, gave up on %s", len(report.requeued), len(report.given_up))
    return report


def _requeue(
    *,
    turn_id: str,
    tenant_id: str,
    session_id: str,
    state: ManagedTurnState,
    moment: datetime,
    lease: timedelta,
) -> bool:
    """Hand the turn back to the queue, moving its deadline out of the way.

    The UPDATE carries the state we observed and the expired deadline, so a second sweeper
    racing on the same row matches nothing and the turn is recovered once.
    """
    with session_factory.create_session() as session:
        moved = session.execute(
            update(ManagedSessionTurn)
            .where(
                ManagedSessionTurn.id == turn_id,
                ManagedSessionTurn.state == state,
                ManagedSessionTurn.lease_expires_at < moment,
            )
            .values(
                state=ManagedTurnState.QUEUED,
                lease_owner=None,
                lease_expires_at=moment + lease,
            )
        ).rowcount
        if not moved:
            return False

        managed = session.scalar(
            select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
        )
        if managed is None:
            # The session is gone; the turn is now queued against nothing and the worker that
            # picks it up will find that out and stop. Nothing left to announce.
            session.commit()
            return False
        if managed.status == ManagedSessionStatus.RUNNING:
            # Tells a client watching the stream that the silence is being dealt with. It resends
            # nothing and waits for the next session.status_running, which the claim emits.
            ManagedSessionService.mark_rescheduling(session=session, managed=managed)
        session.commit()
    logger.warning("managed turn %s was not being tended (%s); re-queued", turn_id, state)
    return True


def _give_up(*, turn_id: str, tenant_id: str, session_id: str, moment: datetime, attempt: int) -> bool:
    """Fail the turn and return the session to idle with the reason on its history."""
    message = f"no worker completed this turn after {attempt} attempts"
    with session_factory.create_session() as session:
        failed = session.execute(
            update(ManagedSessionTurn)
            .where(
                ManagedSessionTurn.id == turn_id,
                ManagedSessionTurn.state == ManagedTurnState.CLAIMED,
                ManagedSessionTurn.lease_expires_at < moment,
            )
            .values(
                state=ManagedTurnState.FAILED,
                lease_owner=None,
                lease_expires_at=None,
                error=message,
            )
        ).rowcount
        if not failed:
            return False

        managed = session.scalar(
            select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
        )
        if managed is not None and managed.status not in (
            ManagedSessionStatus.IDLE,
            ManagedSessionStatus.TERMINATED,
        ):
            ManagedSessionService.append_event(
                session=session,
                managed=managed,
                event_type=ManagedEventType.SESSION_ERROR,
                data=session_error(
                    reason="worker_lost",
                    message=message,
                    # Retryable by the caller, not by us: sending the message again starts a
                    # fresh turn, which is the right move if the cause was one bad node.
                    retryable=True,
                ),
            )
            ManagedSessionService.mark_idle(
                session=session, managed=managed, stop_reason=ManagedSessionStopReason.ERROR
            )
        session.commit()
    logger.error("managed turn %s gave up after %s attempts", turn_id, attempt)
    return True


__all__ = ["SweepReport", "sweep_stale_turns"]
