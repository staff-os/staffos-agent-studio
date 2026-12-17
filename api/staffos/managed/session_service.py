"""Session lifecycle and event history for the Managed Agents surface.

This module is the control plane's half of the split described in
`docs/staffos/managed-agents-comparison.md` §5.1: it owns session state and the event ledger,
and it never runs an agent. Starting work means appending a turn row and handing it to the task
queue; the execution plane picks it up from there.

Every method takes its ``Session`` rather than reaching for ``db.session``, so the rules can be
tested against a real database instead of a mock that agrees with whatever the code does. The
caller owns the transaction boundary and the commit.

Two rules in here are easy to misread as arbitrary:

**A send is refused while a turn is in flight (409).** Claude Managed Agents accepts one and
treats it as steering; we do not, because steering requires injecting a user turn into a
running agent loop and this runtime resumes from snapshots between turns instead. Accepting the
message and silently queueing it would be worse than refusing: the caller would have no way to
tell whether the agent saw it during this turn or the next.

**Appending an event allocates its cursor from the session row.** The sequence is bumped with
an UPDATE ... RETURNING against the session, so the database serialises concurrent appends. Two
writers racing on the same session cannot produce the same ``seq``, and the history cannot
develop a hole that a paging client would stop at.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from configs import dify_config
from libs.datetime_utils import naive_utc_now
from libs.uuid_utils import uuidv7
from models.agent import Agent, AgentConfigSnapshot, AgentStatus

from .budget import BudgetCurrencyMismatchError, is_reached, parse_budget
from .errors import (
    AgentNotFoundError,
    BudgetNotAttachableError,
    EventTypeNotAcceptedError,
    InvalidBudgetError,
    InvalidEventError,
    SessionBudgetReachedError,
    SessionBusyError,
    SessionNotFoundError,
    SessionTerminatedError,
)
from .events import (
    CLIENT_SENDABLE_EVENT_TYPES,
    TURN_STARTING_EVENT_TYPES,
    ManagedEventType,
    status_idle,
)
from .models import (
    ManagedSession,
    ManagedSessionEvent,
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)

logger = logging.getLogger(__name__)

#: Statuses from which a new turn may be started.
_ACCEPTS_WORK = (ManagedSessionStatus.IDLE,)

#: Statuses that mean a turn is already in flight.
_IN_FLIGHT = (ManagedSessionStatus.RUNNING, ManagedSessionStatus.RESCHEDULING)


@dataclass(frozen=True, slots=True)
class AppendedEvent:
    """What an append produced, without handing the ORM row to callers."""

    id: str
    seq: int
    type: str
    data: dict[str, Any] | None
    run_id: str | None


@dataclass(frozen=True, slots=True)
class SendResult:
    """Outcome of one send-events call."""

    events: tuple[AppendedEvent, ...]
    #: Set when the send started a turn. The caller dispatches this to the queue after commit --
    #: never before, or a worker can claim a turn whose session row is not visible yet.
    turn_id: str | None


class ManagedSessionService:
    """Create, read and drive managed sessions."""

    # ------------------------------------------------------------------ create

    @classmethod
    def create(
        cls,
        *,
        session: Session,
        tenant_id: str,
        agent_id: str,
        agent_config_version_id: str | None = None,
        environment_id: str | None = None,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
    ) -> ManagedSession:
        """Register a session against one pinned Agent configuration.

        No sandbox is allocated here. The reference products provision one at creation so the
        first tool call does not pay the cold start, and §5.6 keeps a warm pool for exactly
        that; until the pool exists, allocating eagerly would mean every created-but-never-used
        session holds a 2 GiB container. The first turn allocates instead, which also lets an
        allocation failure surface as a ``session.error`` on the stream the caller is already
        watching rather than as an error from create.
        """
        agent = session.scalar(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == tenant_id,
                Agent.status == AgentStatus.ACTIVE,
            )
        )
        if agent is None:
            raise AgentNotFoundError("agent is unavailable")

        version_id = agent_config_version_id or agent.active_config_snapshot_id
        if version_id is None:
            raise AgentNotFoundError("agent has no published configuration to pin")
        # Pinning is only meaningful if the version actually belongs to this agent; without the
        # check a caller could run agent A's session against agent B's configuration.
        snapshot = session.scalar(
            select(AgentConfigSnapshot).where(
                AgentConfigSnapshot.id == version_id,
                AgentConfigSnapshot.agent_id == agent_id,
                AgentConfigSnapshot.tenant_id == tenant_id,
            )
        )
        if snapshot is None:
            raise AgentNotFoundError("agent configuration version is unavailable")

        if environment_id is not None:
            # Resolved now rather than when the first turn allocates a sandbox: an environment
            # that does not exist is the caller's mistake, and reporting it from create is the
            # difference between a 404 on the request that made it and a session.error minutes
            # later on a stream nobody is watching yet.
            from .environment_service import ManagedEnvironmentService

            ManagedEnvironmentService.get_for_session(
                session=session, tenant_id=tenant_id, environment_id=environment_id
            )

        # Parsed now so a malformed budget is a 400 on create rather than a crash on the first
        # turn's spend check. The stored document stays the caller's -- normalising it would
        # make a read return something the caller did not write.
        try:
            parse_budget(budget)
        except ValueError as exc:
            raise InvalidBudgetError(str(exc)) from exc

        managed = ManagedSession(
            id=str(uuidv7()),
            tenant_id=tenant_id,
            agent_id=agent_id,
            agent_config_version_id=version_id,
            agent_config_version_kind="snapshot",
            environment_id=environment_id,
            title=title,
            session_metadata=metadata or None,
            budget=budget or None,
            status=ManagedSessionStatus.IDLE,
            event_seq=0,
        )
        session.add(managed)
        session.flush()
        return managed

    # -------------------------------------------------------------------- read

    @classmethod
    def get(cls, *, session: Session, tenant_id: str, session_id: str) -> ManagedSession:
        managed = session.scalar(
            select(ManagedSession).where(
                ManagedSession.id == session_id,
                ManagedSession.tenant_id == tenant_id,
            )
        )
        if managed is None:
            raise SessionNotFoundError("session not found")
        return managed

    @classmethod
    def sandbox_ref_status(cls, *, session: Session, refs: Sequence[str]) -> dict[str, bool]:
        """For each of these sandbox ids, is the managed session holding it still live?

        The gateway asks Dify what to do with containers nobody has touched in a week, and until
        this existed a managed session's sandbox came back ``unknown`` -- indistinguishable from
        an orphan -- because the only tables consulted were the Agent Binding ones. A long task
        that went quiet over a weekend would eventually have its Home reclaimed.

        Live means "not terminated", and archived does not enter into it: archiving is a
        timestamp on the record, the session can still be sent work, and the sandbox it would
        resume into has to survive.

        Refs no row mentions are absent from the result rather than mapped to ``False``. The
        caller is merging several tables, and "I have never heard of this" has to stay
        distinguishable from "I know it and it is finished" all the way up -- one is an orphan
        the gateway may reclaim after its own idle threshold, the other it may reclaim now.
        """
        if not refs:
            return {}

        wanted = list(refs)
        rows = session.execute(
            select(
                ManagedSession.backend_binding_ref,
                ManagedSession.backend_workspace_ref,
                ManagedSession.status,
            ).where(ManagedSession.backend_binding_ref.in_(wanted) | ManagedSession.backend_workspace_ref.in_(wanted))
        ).all()

        found: dict[str, bool] = {}
        asked = set(wanted)
        for binding_ref, workspace_ref, status in rows:
            live = status != ManagedSessionStatus.TERMINATED
            for ref in (binding_ref, workspace_ref):
                if ref in asked:
                    # One physical sandbox can be named by both columns of one row, and two rows
                    # could in principle name the same id; any live session keeps it alive.
                    found[ref] = found.get(ref, False) or live
        return found

    @classmethod
    def list(
        cls,
        *,
        session: Session,
        tenant_id: str,
        agent_id: str | None = None,
        status: ManagedSessionStatus | None = None,
        include_archived: bool = False,
        after: str | None = None,
        limit: int = 20,
    ) -> list[ManagedSession]:
        """List sessions newest first, paged by an opaque id cursor.

        The cursor is the last id of the previous page rather than an offset: sessions are
        created while a client pages, and an offset would silently skip or repeat rows.
        ``id`` is uuidv7, so ordering by it is ordering by creation time.
        """
        query = select(ManagedSession).where(ManagedSession.tenant_id == tenant_id)
        if agent_id is not None:
            query = query.where(ManagedSession.agent_id == agent_id)
        if status is not None:
            query = query.where(ManagedSession.status == status)
        if not include_archived:
            query = query.where(ManagedSession.archived_at.is_(None))
        if after:
            query = query.where(ManagedSession.id < after)
        query = query.order_by(ManagedSession.id.desc()).limit(limit)
        return list(session.scalars(query).all())

    # ------------------------------------------------------------------ update

    @classmethod
    def update(
        cls,
        *,
        session: Session,
        tenant_id: str,
        session_id: str,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        clear_budget: bool = False,
    ) -> tuple[ManagedSession, dict[str, Any]]:
        """Apply a partial update and report which fields actually changed.

        The changed-field map is what goes onto the ``session.updated`` event; both reference
        products publish only the changed fields, so a client can apply the delta without
        re-fetching.
        """
        managed = cls.get(session=session, tenant_id=tenant_id, session_id=session_id)
        changed: dict[str, Any] = {}

        if title is not None and title != managed.title:
            managed.title = title
            changed["title"] = title
        if metadata is not None and metadata != managed.session_metadata:
            managed.session_metadata = metadata
            changed["metadata"] = metadata
        if clear_budget:
            if managed.budget is not None:
                managed.budget = None
                changed["budget"] = None
        elif budget is not None:
            if managed.budget is None:
                raise BudgetNotAttachableError("a session created without a budget cannot be given one")
            if budget != managed.budget:
                try:
                    parse_budget(budget)
                except ValueError as exc:
                    raise InvalidBudgetError(str(exc)) from exc
                managed.budget = budget
                changed["budget"] = budget
        return managed, changed

    @classmethod
    def archive(cls, *, session: Session, tenant_id: str, session_id: str) -> ManagedSession:
        """Mark the session archived without changing what it was doing.

        Archiving is a timestamp, not a status: a session archived mid-turn still reports
        ``running`` until that turn ends, which is what lets an operator archive a runaway
        session without losing the record of why it was running.
        """
        managed = cls.get(session=session, tenant_id=tenant_id, session_id=session_id)
        if managed.archived_at is None:
            managed.archived_at = naive_utc_now()
        return managed

    # ------------------------------------------------------------- send events

    @classmethod
    def send_events(
        cls,
        *,
        session: Session,
        tenant_id: str,
        session_id: str,
        events: Sequence[dict[str, Any]],
    ) -> SendResult:
        """Append caller events and, when one of them starts work, queue a turn.

        Validation is all-or-nothing: a batch with one bad event appends none of it. A partial
        append would leave the caller unable to tell which half landed, and the history is
        append-only so there is no taking it back.
        """
        if not events:
            raise InvalidEventError("at least one event is required")

        managed = cls.get(session=session, tenant_id=tenant_id, session_id=session_id)
        if managed.status == ManagedSessionStatus.TERMINATED:
            raise SessionTerminatedError("session is terminated")

        parsed = [cls._validate_event(event) for event in events]
        starts_work = any(event_type in TURN_STARTING_EVENT_TYPES for event_type, _ in parsed)

        if starts_work and managed.status in _IN_FLIGHT:
            raise SessionBusyError("a turn is already running; wait for session.status_idle")

        # Checked before anything is appended, so a refused send leaves the history untouched.
        # Non-work events -- a tool confirmation, an answer to an ask_human -- are still
        # accepted: they finish something already paid for rather than starting something new.
        if starts_work and cls._budget_reached(managed):
            raise SessionBudgetReachedError("this session has spent its budget")

        appended = [
            cls.append_event(
                session=session,
                managed=managed,
                event_type=event_type,
                data=data,
            )
            for event_type, data in parsed
        ]

        turn_id: str | None = None
        if starts_work:
            turn = ManagedSessionTurn(
                id=str(uuidv7()),
                session_id=managed.id,
                tenant_id=tenant_id,
                state=ManagedTurnState.QUEUED,
                attempt=0,
                # A deadline from the moment the turn is queued, not from the moment a worker
                # takes it. Both halves of "nobody is tending this turn" then read the same
                # column: a dispatch the broker lost never reaches a worker, and a worker that
                # died stops renewing -- see staffos/managed/recovery.py.
                lease_expires_at=naive_utc_now() + timedelta(seconds=dify_config.STAFFOS_MANAGED_TURN_LEASE_SECONDS),
            )
            session.add(turn)
            managed.status = ManagedSessionStatus.RUNNING
            managed.stop_reason = None
            appended.append(
                cls.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_STATUS_RUNNING,
                    data=None,
                )
            )
            turn_id = turn.id

        return SendResult(events=tuple(appended), turn_id=turn_id)

    @staticmethod
    def _budget_reached(managed: ManagedSession) -> bool:
        """Has this session spent its limit?

        A currency mismatch is treated as reached rather than as not reached. The two wrong
        answers are "enforce against a number that means something else" and "quietly stop
        enforcing"; of those, stopping the session is the one an operator finds out about.
        """
        try:
            return is_reached(managed.budget, managed.usage)
        except BudgetCurrencyMismatchError:
            logger.warning("managed session %s has a budget in another currency than its usage", managed.id)
            return True

    @staticmethod
    def _validate_event(event: dict[str, Any]) -> tuple[ManagedEventType, dict[str, Any] | None]:
        raw_type = event.get("type")
        if not isinstance(raw_type, str):
            raise InvalidEventError("event.type is required")
        try:
            event_type = ManagedEventType(raw_type)
        except ValueError as exc:
            raise InvalidEventError(f"unknown event type: {raw_type}") from exc
        if event_type not in CLIENT_SENDABLE_EVENT_TYPES:
            raise EventTypeNotAcceptedError(f"{raw_type} is emitted by the platform and cannot be sent")

        data = {key: value for key, value in event.items() if key != "type"} or None
        if event_type == ManagedEventType.USER_MESSAGE:
            content = (data or {}).get("content")
            if not isinstance(content, list) or not content:
                raise InvalidEventError("user.message requires a non-empty content list")
        return event_type, data

    # ------------------------------------------------------------ event ledger

    @classmethod
    def append_event(
        cls,
        *,
        session: Session,
        managed: ManagedSession,
        event_type: ManagedEventType,
        data: dict[str, Any] | None,
        run_id: str | None = None,
    ) -> AppendedEvent:
        """Append one event, allocating its cursor from the session row.

        The UPDATE ... RETURNING is what makes the sequence safe under concurrency: the database
        holds the session row for the duration, so two appends racing on one session are ordered
        rather than colliding. Do not replace it with ``managed.event_seq + 1`` computed in
        Python -- that reads a value the other writer is about to change.
        """
        seq = session.execute(
            update(ManagedSession)
            .where(ManagedSession.id == managed.id)
            .values(event_seq=ManagedSession.event_seq + 1)
            .returning(ManagedSession.event_seq)
        ).scalar_one()

        row = ManagedSessionEvent(
            id=str(uuidv7()),
            session_id=managed.id,
            tenant_id=managed.tenant_id,
            seq=seq,
            run_id=run_id,
            type=event_type.value,
            data=data,
        )
        session.add(row)
        # Keep the in-memory object consistent with what the UPDATE just wrote, so a caller that
        # appends twice in one transaction does not hand a stale row to the next append.
        managed.event_seq = seq
        return AppendedEvent(id=row.id, seq=seq, type=event_type.value, data=data, run_id=run_id)

    @classmethod
    def list_events(
        cls,
        *,
        session: Session,
        tenant_id: str,
        session_id: str,
        after: int = 0,
        limit: int = 100,
    ) -> list[ManagedSessionEvent]:
        """Return events with ``seq`` greater than ``after``, oldest first.

        Oldest first because this is a replay: a client resuming a dropped stream passes the
        last seq it saw and applies what comes back in order.
        """
        # Scoped through the session row so a caller cannot read another tenant's history by
        # guessing a session id.
        cls.get(session=session, tenant_id=tenant_id, session_id=session_id)
        query = (
            select(ManagedSessionEvent)
            .where(
                ManagedSessionEvent.session_id == session_id,
                ManagedSessionEvent.seq > after,
            )
            .order_by(ManagedSessionEvent.seq.asc())
            .limit(limit)
        )
        return list(session.scalars(query).all())

    # ------------------------------------------------------------ state moves

    @classmethod
    def mark_idle(
        cls,
        *,
        session: Session,
        managed: ManagedSession,
        stop_reason: ManagedSessionStopReason,
    ) -> AppendedEvent:
        """End the current turn and publish why it ended."""
        managed.status = ManagedSessionStatus.IDLE
        managed.stop_reason = stop_reason.value
        return cls.append_event(
            session=session,
            managed=managed,
            event_type=ManagedEventType.SESSION_STATUS_IDLE,
            data=status_idle(stop_reason.value),
        )

    @classmethod
    def mark_rescheduling(cls, *, session: Session, managed: ManagedSession) -> AppendedEvent:
        """Signal that a transient failure is being retried.

        The client does not resend anything; it keeps its stream open and waits for the next
        ``session.status_running``. Both reference products behave this way and clients are
        written against it.
        """
        managed.status = ManagedSessionStatus.RESCHEDULING
        return cls.append_event(
            session=session,
            managed=managed,
            event_type=ManagedEventType.SESSION_STATUS_RESCHEDULING,
            data=None,
        )

    @classmethod
    def mark_terminated(cls, *, session: Session, managed: ManagedSession, reason: str) -> AppendedEvent:
        managed.status = ManagedSessionStatus.TERMINATED
        managed.stop_reason = reason
        return cls.append_event(
            session=session,
            managed=managed,
            event_type=ManagedEventType.SESSION_STATUS_TERMINATED,
            data={"reason": reason},
        )

    @classmethod
    def cancel(cls, *, session: Session, tenant_id: str, session_id: str) -> tuple[ManagedSession, bool]:
        """Request that the running turn stop. Returns the session and whether work was in flight.

        Idempotent on an idle session -- the caller gets a 200 and nothing changes -- because a
        client that cannot tell whether its cancel arrived will send it again, and a second
        cancel that errors would look like the first one failed.
        """
        managed = cls.get(session=session, tenant_id=tenant_id, session_id=session_id)
        if managed.status not in _IN_FLIGHT:
            return managed, False

        cls.append_event(
            session=session,
            managed=managed,
            event_type=ManagedEventType.USER_INTERRUPT,
            data=None,
        )
        # The turn row is what the worker checks; flipping it here is what makes the cancel
        # visible to a worker running in another process.
        session.execute(
            update(ManagedSessionTurn)
            .where(
                ManagedSessionTurn.session_id == managed.id,
                ManagedSessionTurn.state.in_((ManagedTurnState.QUEUED, ManagedTurnState.CLAIMED)),
            )
            .values(state=ManagedTurnState.FAILED, error="cancelled by user")
        )
        cls.mark_idle(session=session, managed=managed, stop_reason=ManagedSessionStopReason.INTERRUPTED)
        return managed, True


__all__ = ["AppendedEvent", "ManagedSessionService", "SendResult"]
