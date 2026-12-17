"""Execute one managed session turn against the Agent backend.

This is the execution half of the split: the control plane decided *that* a turn should run,
this decides *what happens while it does*. It claims the turn, makes sure the session has a
sandbox, builds the run request from the Agent configuration the session pinned, streams the
run, writes the public events, and leaves the session idle with a resumable snapshot.

Three things in here are load-bearing and easy to undo by accident:

**The claim is a conditional UPDATE, not a read-then-write.** A queue redelivers; two workers
can be handed the same turn. Only the one whose UPDATE matched a ``queued`` row proceeds, and
the other returns without touching anything. Replacing this with "read the row, check the
state, write it" reintroduces the race the state column exists to close.

**Network calls happen outside open transactions.** Creating a sandbox and streaming a run take
seconds to minutes; holding a database transaction across either of them parks a connection and
a row lock for that whole time. Each phase opens its own short transaction to record what it
learned.

**A failed turn still ends the session cleanly.** Whatever goes wrong -- the backend is down,
the sandbox will not start, the run fails -- the session must come back to ``idle`` with a
``session.error`` in its history. A session left in ``running`` accepts no further work and
gives the caller nothing to read, which is the one outcome worse than the failure itself.

The failure this cannot handle by itself is the worker being killed, because then no code here
runs at all. That is what the lease is for: the claim stamps this worker's identity and a
deadline on the turn row, the streaming loop pushes the deadline forward as it goes, and
``staffos/managed/recovery.py`` recovers whatever stopped being renewed. The other side of the
same coin is that this worker must stop when it no longer holds the lease -- see ``_should_stop``.
"""

from __future__ import annotations

import json
import logging
import os
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from dify_agent.protocol import CreateExecutionBindingRequest, SandboxSpec
from dify_agent.protocol.snapshot import SessionSnapshot
from sqlalchemy import select, update

from clients.agent_backend import (
    AgentBackendError,
    AgentBackendRunCancelledInternalEvent,
    AgentBackendRunClient,
    AgentBackendRunEventAdapter,
    AgentBackendRunFailedInternalEvent,
    AgentBackendRunSucceededInternalEvent,
)
from clients.agent_backend.factory import create_agent_backend_client, create_agent_backend_run_client
from configs import dify_config
from core.app.apps.agent_app.runtime_request_builder import AgentAppRuntimeRequestBuilder
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from libs.uuid_utils import uuidv7
from models.agent import Agent, AgentConfigSnapshot

from .budget import BudgetCurrencyMismatchError, accumulate, is_reached
from .errors import ManagedAgentsError
from .events import ManagedEventType, session_error, session_usage
from .models import (
    ManagedSession,
    ManagedSessionStatus,
    ManagedSessionStopReason,
    ManagedSessionTurn,
    ManagedTurnState,
)
from .request_builder import ManagedRunRequestBuildError, build_managed_run_request
from .session_service import ManagedSessionService
from .translation import TurnTranslator
from .webhooks import notify as notify_webhooks

logger = logging.getLogger(__name__)

#: Renew the lease once this fraction of it has been used. A third leaves room for two missed
#: renewals -- a slow query, a paused container -- before the sweep would consider this worker
#: dead, which is the margin that keeps recovery from firing on a worker that is merely busy.
_LEASE_RENEW_FRACTION = 3.0


@dataclass(frozen=True, slots=True)
class TurnOutcome:
    """What one turn ended up doing, for the caller's logs and tests."""

    ran: bool
    stop_reason: ManagedSessionStopReason | None = None
    run_id: str | None = None


class ManagedTurnRunner:
    """Run one queued turn to completion.

    The client and the request builder are injected so tests can drive the whole path against
    the deterministic fake backend rather than a mock of this class's own behaviour.
    """

    def __init__(
        self,
        *,
        run_client: AgentBackendRunClient | None = None,
        binding_client_factory: Callable[[], Any] | None = None,
        request_builder: AgentAppRuntimeRequestBuilder | None = None,
    ) -> None:
        self._run_client = run_client
        self._binding_client_factory = binding_client_factory
        # Injected so a test can exercise this class's own job -- claiming, translating,
        # finalising -- without also standing up model providers and tool registries. Assembling
        # the request is the Agent App builder's job and has its own tests.
        self._request_builder = request_builder
        self._adapter = AgentBackendRunEventAdapter()
        # Identifies this runner in the turn row's ``lease_owner``. Host and pid alone are not
        # enough: one worker process runs several turns concurrently, and the lease has to
        # distinguish "I still hold this" from "a sibling in my own process took it over".
        self._worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuidv7()}"
        self._renew_at: datetime | None = None

    @property
    def _lease(self) -> timedelta:
        return timedelta(seconds=dify_config.STAFFOS_MANAGED_TURN_LEASE_SECONDS)

    # ------------------------------------------------------------------ entry

    def run(self, *, tenant_id: str, session_id: str, turn_id: str) -> TurnOutcome:
        if not self._claim(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id):
            # Redelivery of a turn somebody else already took, or one that was cancelled
            # between queueing and delivery. Either way there is nothing to do.
            logger.info("managed turn %s was not claimable; skipping", turn_id)
            return TurnOutcome(ran=False)

        try:
            binding_ref = self._ensure_sandbox(tenant_id=tenant_id, session_id=session_id)
            request, run_metadata = self._build_request(
                tenant_id=tenant_id, session_id=session_id, backend_binding_ref=binding_ref
            )
        except (ManagedAgentsError, ManagedRunRequestBuildError, AgentBackendError) as exc:
            self._fail(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id, exc=exc)
            return TurnOutcome(ran=True, stop_reason=ManagedSessionStopReason.ERROR)

        return self._stream_run(
            tenant_id=tenant_id,
            session_id=session_id,
            turn_id=turn_id,
            request=request,
            run_metadata=run_metadata,
        )

    # ------------------------------------------------------------------ claim

    def _claim(self, *, tenant_id: str, session_id: str, turn_id: str) -> bool:
        """Take the turn if it is still queued. See the module docstring on why this is an UPDATE.

        The claim also takes the lease: this worker's identity and a deadline go onto the row in
        the same statement that flips the state, so there is no window in which a turn is
        ``claimed`` by nobody and the sweep would read it as abandoned.

        A session in ``rescheduling`` is put back to ``running`` here rather than by whoever
        requeued the turn. Recovery decided that a retry *should* happen; this is the moment one
        actually did, and a client watching the stream needs ``session.status_running`` to mean
        that an agent is working again.
        """
        now = naive_utc_now()
        with session_factory.create_session() as session:
            claimed = session.execute(
                update(ManagedSessionTurn)
                .where(
                    ManagedSessionTurn.id == turn_id,
                    ManagedSessionTurn.tenant_id == tenant_id,
                    ManagedSessionTurn.state == ManagedTurnState.QUEUED,
                )
                .values(
                    state=ManagedTurnState.CLAIMED,
                    lease_owner=self._worker_id,
                    lease_expires_at=now + self._lease,
                    attempt=ManagedSessionTurn.attempt + 1,
                )
            ).rowcount
            resumed = None
            if claimed:
                managed = session.scalar(
                    select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
                )
                if managed is not None and managed.status == ManagedSessionStatus.RESCHEDULING:
                    managed.status = ManagedSessionStatus.RUNNING
                    resumed = ManagedSessionService.append_event(
                        session=session,
                        managed=managed,
                        event_type=ManagedEventType.SESSION_STATUS_RUNNING,
                        data=None,
                    )
            session.commit()

        if claimed:
            self._renew_at = now + self._lease / _LEASE_RENEW_FRACTION
            self._publish(tenant_id=tenant_id, session_id=session_id, events=[resumed])
        return bool(claimed)

    def _should_stop(self, *, turn_id: str) -> bool:
        """Between stream events: renew the lease, and report whether to abandon the turn.

        Read fresh every time rather than cached -- the whole point is to notice a decision made
        by another process after this one started. Three of those decisions land in the same
        place, so one check covers them all: a user cancelled (the row is ``failed``), recovery
        decided this worker was dead and requeued the turn (``queued``, or ``claimed`` under
        somebody else's name), or the session was deleted underneath us.

        Stopping when the lease is gone is not politeness. Recovery has already handed this turn
        to another worker; continuing would mean two workers appending to one session's history.
        """
        renewing = self._renew_at is not None and naive_utc_now() >= self._renew_at
        with session_factory.create_session() as session:
            if renewing:
                now = naive_utc_now()
                renewed = session.execute(
                    update(ManagedSessionTurn)
                    .where(
                        ManagedSessionTurn.id == turn_id,
                        ManagedSessionTurn.state == ManagedTurnState.CLAIMED,
                        ManagedSessionTurn.lease_owner == self._worker_id,
                    )
                    .values(lease_expires_at=now + self._lease)
                ).rowcount
                session.commit()
                if renewed:
                    self._renew_at = now + self._lease / _LEASE_RENEW_FRACTION

            row = session.execute(
                select(ManagedSessionTurn.state, ManagedSessionTurn.lease_owner).where(ManagedSessionTurn.id == turn_id)
            ).first()

        if row is None:
            return True
        state, owner = row
        if state != ManagedTurnState.CLAIMED or owner != self._worker_id:
            logger.warning("managed turn %s lost its lease (state=%s owner=%s); stopping", turn_id, state, owner)
            return True
        return False

    # ---------------------------------------------------------------- sandbox

    def _ensure_sandbox(self, *, tenant_id: str, session_id: str) -> str:
        """Return the session's backend binding ref, allocating one on first use.

        Allocation is deliberately lazy -- see ``ManagedSessionService.create``. The refs are
        written back in their own transaction so a crash between the backend call and the commit
        leaves an orphan the gateway's reclaim sweep can collect, rather than a session holding
        a ref nobody recorded.
        """
        with session_factory.create_session() as session:
            managed = session.scalar(
                select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
            )
            if managed is None:
                raise ManagedAgentsError(f"session {session_id} disappeared before its turn ran")
            if managed.backend_binding_ref:
                return managed.backend_binding_ref
            agent_id = managed.agent_id
            sandbox_spec = _sandbox_spec_for(session=session, managed=managed)

        binding_id = str(uuidv7())
        workspace_id = str(uuidv7())
        with self._binding_client() as client:
            allocation = client.create_execution_binding_sync(
                CreateExecutionBindingRequest(
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    binding_id=binding_id,
                    workspace_id=workspace_id,
                    existing_workspace_ref=None,
                    home_snapshot_ref=None,
                    sandbox_spec=sandbox_spec,
                )
            )

        with session_factory.create_session() as session:
            session.execute(
                update(ManagedSession)
                .where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
                .values(
                    binding_id=binding_id,
                    backend_binding_ref=allocation.binding_ref,
                    backend_workspace_ref=allocation.workspace_ref,
                )
            )
            session.commit()
        return allocation.binding_ref

    def _binding_client(self):
        if self._binding_client_factory is not None:
            return self._binding_client_factory()
        return create_agent_backend_client(
            base_url=dify_config.AGENT_BACKEND_BASE_URL or "",
            api_token=dify_config.AGENT_BACKEND_API_TOKEN,
            timeout=dify_config.AGENT_BACKEND_HOME_SNAPSHOT_TIMEOUT_SECONDS,
        )

    # ---------------------------------------------------------------- request

    def _build_request(self, *, tenant_id: str, session_id: str, backend_binding_ref: str):
        with session_factory.create_session() as session:
            managed = session.scalar(
                select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
            )
            if managed is None:
                raise ManagedAgentsError(f"session {session_id} disappeared before its turn ran")
            agent = session.get(Agent, managed.agent_id)
            snapshot = session.get(AgentConfigSnapshot, managed.agent_config_version_id)
            if agent is None or snapshot is None:
                raise ManagedAgentsError("the agent configuration this session pinned is gone")

            prompt = ManagedTurnRunner._latest_user_prompt(session=session, managed=managed)
            session_snapshot = (
                SessionSnapshot.model_validate_json(managed.last_snapshot) if managed.last_snapshot else None
            )
            return build_managed_run_request(
                tenant_id=tenant_id,
                session_id=session_id,
                agent=agent,
                config_snapshot=snapshot,
                backend_binding_ref=backend_binding_ref,
                user_prompt=prompt,
                session_snapshot=session_snapshot,
                builder=self._request_builder,
            )

    @staticmethod
    def _latest_user_prompt(*, session, managed: ManagedSession) -> str:
        """Reconstruct the prompt from the newest ``user.message`` in the history.

        Read back from the ledger rather than carried through the queue: the queue message is
        then just an id, so redelivering it after a restart cannot resurrect a stale prompt, and
        the history stays the single account of what the agent was asked.
        """
        from .models import ManagedSessionEvent

        row = session.scalar(
            select(ManagedSessionEvent)
            .where(
                ManagedSessionEvent.session_id == managed.id,
                ManagedSessionEvent.type == ManagedEventType.USER_MESSAGE.value,
            )
            .order_by(ManagedSessionEvent.seq.desc())
            .limit(1)
        )
        if row is None or not isinstance(row.data, dict):
            raise ManagedAgentsError("the turn has no user message to run")
        blocks = row.data.get("content")
        if not isinstance(blocks, list):
            raise ManagedAgentsError("the turn's user message has no content")
        text = "\n".join(
            block["text"]
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        )
        if not text.strip():
            raise ManagedAgentsError("the turn's user message carries no text")
        return text

    # ------------------------------------------------------------------- run

    def _stream_run(
        self,
        *,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        request,
        run_metadata: dict[str, Any],
    ) -> TurnOutcome:
        client = self._run_client or create_agent_backend_run_client(
            base_url=dify_config.AGENT_BACKEND_BASE_URL,
            api_token=dify_config.AGENT_BACKEND_API_TOKEN,
            use_fake=dify_config.AGENT_BACKEND_USE_FAKE,
            fake_scenario=dify_config.AGENT_BACKEND_FAKE_SCENARIO,
            stream_read_timeout_seconds=dify_config.AGENT_BACKEND_STREAM_READ_TIMEOUT_SECONDS,
            stream_max_reconnects=dify_config.AGENT_BACKEND_STREAM_MAX_RECONNECTS,
        )

        try:
            created = client.create_run(request)
        except AgentBackendError as exc:
            self._fail(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id, exc=exc)
            return TurnOutcome(ran=True, stop_reason=ManagedSessionStopReason.ERROR)

        run_id = created.run_id
        self._record_run_id(turn_id=turn_id, run_id=run_id)
        translator = TurnTranslator()
        terminal: Any = None

        try:
            for public_event in client.stream_events(run_id, should_stop=lambda: self._should_stop(turn_id=turn_id)):
                for internal in self._adapter.adapt(public_event):
                    for event_type, data in translator.translate(internal):
                        self._append(
                            tenant_id=tenant_id,
                            session_id=session_id,
                            event_type=event_type,
                            data=data,
                            run_id=run_id,
                        )
                    if isinstance(
                        internal,
                        AgentBackendRunSucceededInternalEvent
                        | AgentBackendRunFailedInternalEvent
                        | AgentBackendRunCancelledInternalEvent,
                    ):
                        terminal = internal
        except AgentBackendError as exc:
            self._fail(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id, exc=exc, run_id=run_id)
            return TurnOutcome(ran=True, stop_reason=ManagedSessionStopReason.ERROR, run_id=run_id)

        _ = run_metadata
        return self._finalize(
            tenant_id=tenant_id,
            session_id=session_id,
            turn_id=turn_id,
            run_id=run_id,
            translator=translator,
            terminal=terminal,
        )

    # -------------------------------------------------------------- finalize

    def _finalize(
        self,
        *,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        run_id: str,
        translator: TurnTranslator,
        terminal: Any,
    ) -> TurnOutcome:
        """Write the assembled message, the snapshot and the closing status in one transaction.

        One transaction on purpose: a client that sees ``session.status_idle`` will immediately
        send the next message, and that message's turn resumes from the snapshot. If the status
        were committed before the snapshot, the next turn could start from the turn before last.

        Nothing is written at all if the lease is gone. Recovery only requeues a turn it believes
        nobody is running, so the replacement worker owns the session's ending; a straggler
        idling the session here would close a turn that is still in flight.
        """
        if not self._release_turn(turn_id=turn_id, state=ManagedTurnState.DONE, run_id=run_id):
            logger.warning("managed turn %s finished without its lease; leaving the session to its new owner", turn_id)
            return TurnOutcome(ran=True, run_id=run_id)

        with session_factory.create_session() as session:
            managed = session.scalar(
                select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
            )
            if managed is None:
                logger.warning("managed session %s vanished while its turn was running", session_id)
                return TurnOutcome(ran=True, run_id=run_id)

            final = translator.final_message() or _message_from_output(terminal)
            if final is not None:
                event_type, data = final
                ManagedSessionService.append_event(
                    session=session, managed=managed, event_type=event_type, data=data, run_id=run_id
                )

            stop_reason = ManagedSessionStopReason.END_TURN
            snapshot = getattr(terminal, "session_snapshot", None)
            usage = getattr(terminal, "usage", None)
            failure = None

            if isinstance(terminal, AgentBackendRunFailedInternalEvent):
                stop_reason = ManagedSessionStopReason.ERROR
                failure = ManagedSessionService.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_ERROR,
                    data=session_error(
                        reason=terminal.reason or "run_failed",
                        message=terminal.error,
                        retryable=False,
                    ),
                    run_id=run_id,
                )
            elif isinstance(terminal, AgentBackendRunCancelledInternalEvent):
                stop_reason = ManagedSessionStopReason.INTERRUPTED
            elif terminal is None:
                # The stream ended without a terminal event. That is a broken run, not a
                # finished one, and saying end_turn here would tell the caller their task
                # completed.
                stop_reason = ManagedSessionStopReason.ERROR
                failure = ManagedSessionService.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_ERROR,
                    data=session_error(
                        reason="stream_ended_without_result",
                        message="the run stream ended before reporting a result",
                        retryable=True,
                    ),
                    run_id=run_id,
                )

            if snapshot is not None:
                managed.last_snapshot = snapshot.model_dump_json()
            if usage:
                # Folding is budget.accumulate's job, not a loop here: money has to add as a
                # decimal, and a session that has run a hundred turns is exactly where a float
                # total drifts by an amount nobody can explain to whoever is paying.
                managed.usage = accumulate(managed.usage, usage)
                ManagedSessionService.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_USAGE,
                    data=session_usage(managed.usage, managed.budget),
                    run_id=run_id,
                )
                # Checked after the spend is recorded and only when the turn otherwise
                # succeeded: a turn that failed should report why it failed, not that the money
                # ran out on the way.
                if stop_reason == ManagedSessionStopReason.END_TURN and _budget_reached(managed):
                    stop_reason = ManagedSessionStopReason.BUDGET_REACHED

            idle = ManagedSessionService.mark_idle(session=session, managed=managed, stop_reason=stop_reason)
            session.commit()

        self._publish(tenant_id=tenant_id, session_id=session_id, events=[failure, idle])
        return TurnOutcome(ran=True, stop_reason=stop_reason, run_id=run_id)

    # ------------------------------------------------------------- bookkeeping

    def _publish(self, *, tenant_id: str, session_id: str, events: Sequence[Any]) -> None:
        """Tell the tenant's webhooks about the status changes this transaction just committed.

        Always after the commit, never inside it: a receiver told that a session went idle and
        then reading a session still marked running has been lied to about the only thing the
        notification said.
        """
        notify_webhooks(tenant_id=tenant_id, session_id=session_id, events=events)

    def _release_turn(
        self, *, turn_id: str, state: ManagedTurnState, run_id: str | None, error: str | None = None
    ) -> bool:
        """Close out the turn row, but only while this worker still holds the lease.

        Returns whether the write landed. A ``False`` is the signal that somebody else now owns
        this turn, and the caller must not touch the session either -- the two decisions have to
        agree or the session ends up idle with a turn still running against it.
        """
        values: dict[str, Any] = {"state": state, "run_id": run_id, "lease_owner": None, "lease_expires_at": None}
        if error is not None:
            values["error"] = error
        with session_factory.create_session() as session:
            released = session.execute(
                update(ManagedSessionTurn)
                .where(
                    ManagedSessionTurn.id == turn_id,
                    ManagedSessionTurn.state == ManagedTurnState.CLAIMED,
                    ManagedSessionTurn.lease_owner == self._worker_id,
                )
                .values(**values)
            ).rowcount
            session.commit()
        return bool(released)

    @staticmethod
    def _record_run_id(*, turn_id: str, run_id: str) -> None:
        with session_factory.create_session() as session:
            session.execute(update(ManagedSessionTurn).where(ManagedSessionTurn.id == turn_id).values(run_id=run_id))
            session.commit()

    @staticmethod
    def _append(
        *,
        tenant_id: str,
        session_id: str,
        event_type: ManagedEventType,
        data: dict[str, Any] | None,
        run_id: str,
    ) -> None:
        with session_factory.create_session() as session:
            managed = session.scalar(
                select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
            )
            if managed is None:
                return
            ManagedSessionService.append_event(
                session=session, managed=managed, event_type=event_type, data=data, run_id=run_id
            )
            session.commit()

    def _fail(
        self,
        *,
        tenant_id: str,
        session_id: str,
        turn_id: str,
        exc: Exception,
        run_id: str | None = None,
    ) -> None:
        """Put the session back to idle with the failure recorded. See the module docstring.

        Guarded by the lease for the same reason ``_finalize`` is: a worker that has already been
        replaced must not report its own failure as the session's, because the replacement may
        well be succeeding.
        """
        logger.exception("managed turn %s failed", turn_id, exc_info=exc)
        if not self._release_turn(turn_id=turn_id, state=ManagedTurnState.FAILED, run_id=run_id, error=str(exc)):
            logger.warning("managed turn %s failed without its lease; leaving the session alone", turn_id)
            return

        failure = None
        idle = None
        with session_factory.create_session() as session:
            managed = session.scalar(
                select(ManagedSession).where(ManagedSession.id == session_id, ManagedSession.tenant_id == tenant_id)
            )
            if managed is not None and managed.status != ManagedSessionStatus.TERMINATED:
                reason = getattr(exc, "reason", None) or type(exc).__name__
                failure = ManagedSessionService.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_ERROR,
                    data=session_error(reason=str(reason), message=str(exc), retryable=False),
                    run_id=run_id,
                )
                idle = ManagedSessionService.mark_idle(
                    session=session, managed=managed, stop_reason=ManagedSessionStopReason.ERROR
                )
            session.commit()

        self._publish(tenant_id=tenant_id, session_id=session_id, events=[failure, idle])


def _budget_reached(managed: ManagedSession) -> bool:
    """Has this session spent its limit? A currency mismatch counts as reached.

    Same rule as the control plane's own check, and for the same reason: of "enforce against a
    number that means something else" and "quietly stop enforcing", stopping the session is the
    one somebody finds out about.
    """
    try:
        return is_reached(managed.budget, managed.usage)
    except BudgetCurrencyMismatchError:
        logger.warning("managed session %s has a budget in another currency than its usage", managed.id)
        return True


def _sandbox_spec_for(*, session, managed: ManagedSession) -> SandboxSpec | None:
    """Turn the session's Environment into the container overrides the backend understands.

    Returns ``None`` when the session names no environment, or when the environment declares
    nothing a container can be built differently from. That is not a shortcut: an absent spec
    is what every caller sent before environments existed, and it is what the whole chain --
    request DTO, backend contract, gateway -- reads as "this deployment's defaults". Sending an
    empty one instead would be a different request for the same intent.

    Read here rather than carried from ``create_session`` because the environment can be edited
    between the session being created and its first turn allocating a sandbox, and the sandbox
    should be built from what the environment says now.

    A missing or retired environment is not an error at this point. Retirement stops new
    sessions, not ones already created against it, and a session whose environment was deleted
    outright is better off running on the deployment defaults than failing a turn over a
    template -- the alternative is an agent that stops working because somebody tidied up.
    """
    if not managed.environment_id:
        return None
    from .models import ManagedEnvironment

    environment = session.scalar(
        select(ManagedEnvironment).where(
            ManagedEnvironment.id == managed.environment_id,
            ManagedEnvironment.tenant_id == managed.tenant_id,
        )
    )
    if environment is None:
        logger.warning(
            "managed session %s names environment %s, which is gone; using deployment defaults",
            managed.id,
            managed.environment_id,
        )
        return None

    config = environment.config or {}
    resources = config.get("resources") or {}
    spec = SandboxSpec(
        image=config.get("image") or None,
        memory_mb=resources.get("memory_mb") or None,
        cpus=resources.get("cpus") or None,
        pids_limit=resources.get("pids_limit") or None,
        setup_script=config.get("setup_script") or None,
    )
    # An environment whose only content is an egress declaration changes nothing about the
    # sandbox -- egress is enforced by the shared proxy, not per container -- and must not turn
    # into a spec the backend then has to interpret.
    if spec.model_dump(exclude_none=True):
        return spec
    return None


def _message_from_output(terminal: Any) -> tuple[ManagedEventType, dict[str, Any]] | None:
    """Publish a successful run's final output when no assistant text was streamed.

    A run that produced structured output, or one whose text arrived as a single terminal
    payload rather than as deltas, would otherwise finish with an empty history: the caller
    would see ``session.status_idle`` and nothing to read. Structured output is rendered as JSON
    text so that ``agent.message`` keeps one content shape regardless of how the agent was
    configured -- a client that has to branch on block types it has never seen is a client that
    breaks the first time somebody enables structured output.
    """
    if not isinstance(terminal, AgentBackendRunSucceededInternalEvent):
        return None
    output = terminal.output
    if output is None or output == "":
        return None
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, sort_keys=True)
    return ManagedEventType.AGENT_MESSAGE, {"content": [{"type": "text", "text": text}]}


__all__ = ["ManagedTurnRunner", "TurnOutcome"]
