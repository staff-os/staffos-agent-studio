"""Hand a queued managed turn to a worker.

The queue is the thing that makes a managed session survive the process that started it. The
control plane commits the turn row, dispatches this task, and returns; whichever worker picks it
up runs the turn to completion and writes the result back. Nothing about the outcome depends on
the HTTP request still being connected, which is the whole point of the surface.

**Dispatch happens after commit, never inside the transaction.** A worker that claims a turn
whose session row has not been committed yet sees a session that does not exist. The
``dispatch_turn`` helper exists to keep that ordering in one place rather than in every caller.

**The queue is configurable and defaults to an existing one.** ``workflow`` is in the default
worker's queue list on every edition, so a deployment that turns this surface on gets working
turns without editing ``CELERY_QUEUES`` -- and a deployment that wants managed turns isolated
from workflow runs sets ``STAFFOS_MANAGED_TURN_QUEUE`` and adds that queue to its workers.
Defaulting to a queue nobody consumes would mean turns that sit in ``running`` forever with no
error anywhere.

**The broker is not the system of record.** ``run_managed_turn_task`` carries only ids, and the
turn row carries the state. That is what lets the periodic sweep below reason about work the
broker can no longer tell us anything about -- a message acked by a worker that then died.
"""

from __future__ import annotations

import logging

from celery import shared_task

from configs import dify_config

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)
def run_managed_turn_task(self, *, tenant_id: str, session_id: str, turn_id: str) -> None:
    """Run one managed turn.

    ``max_retries=0`` on purpose: retrying is the runner's decision, not the broker's. The
    runner already puts the session back to idle with a ``session.error`` when a turn fails, and
    a broker-level retry on top of that would re-run a turn whose failure has already been
    reported to the caller -- producing a second answer to a question the client believes was
    already answered.
    """
    del self
    from .turn_runner import ManagedTurnRunner

    ManagedTurnRunner().run(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id)


@shared_task(queue=dify_config.STAFFOS_MANAGED_TURN_QUEUE, bind=True, max_retries=0, ignore_result=True)
def sweep_managed_turns_task(self) -> None:
    """Recover turns whose worker died. Scheduled by ``extensions/ext_staffos.py``.

    On the same queue as the turns themselves, which looks like a single point of failure and is
    not: recovery re-queues work, so it only accomplishes anything when there is a live worker to
    re-queue onto. Riding the same queue means the sweep arrives exactly when one comes back,
    instead of firing uselessly against an empty fleet from a queue that happened to stay up.

    Safe to run on several beat schedulers at once: every recovery decision is a conditional
    UPDATE carrying the state the sweep observed, so a second sweeper racing on the same row
    matches nothing. See ``staffos/managed/recovery.py``.
    """
    del self
    from .recovery import sweep_stale_turns

    sweep_stale_turns()


@shared_task(queue=dify_config.STAFFOS_MANAGED_TURN_QUEUE, bind=True, max_retries=0, ignore_result=True)
def poll_managed_triggers_task(self) -> None:
    """Start the sessions whose cron came due. Scheduled by ``extensions/ext_staffos.py``.

    ``max_retries=0``: a tick that fails has nothing to retry, because the next tick reads the
    same table and the due rows are still due. Retrying would risk two ticks racing on rows the
    first one has already claimed.

    Safe on several beat schedulers: the claim is ``FOR UPDATE SKIP LOCKED`` and advances
    ``next_run_at`` before committing, so a second poller sees nothing due.
    """
    del self
    from .trigger_service import fire_due_triggers

    fire_due_triggers()


@shared_task(
    queue=dify_config.STAFFOS_MANAGED_TURN_QUEUE,
    bind=True,
    max_retries=dify_config.STAFFOS_MANAGED_WEBHOOK_MAX_RETRIES,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    ignore_result=True,
)
def deliver_webhook_task(self, *, webhook_id: str, payload: dict) -> None:
    """Send one notification, with the broker doing the retrying.

    This is the one place in the package where a broker-level retry is right, and the difference
    from ``run_managed_turn_task`` is worth stating: re-running a turn produces a second answer to
    a question already answered, while re-sending a notification produces a duplicate the receiver
    can recognise -- the payload carries the session id and the event's cursor, which is exactly
    what a receiver dedupes on.

    Backoff with jitter because the usual reason a delivery fails is that the receiver is having a
    bad minute, and a fleet of workers retrying in lockstep is how a bad minute becomes an outage.
    """
    del self
    from .webhook_service import ManagedWebhookService

    ManagedWebhookService.deliver(webhook_id=webhook_id, payload=payload)


def dispatch_webhook(*, webhook_id: str, payload: dict) -> None:
    """Queue one delivery. Call this only after the transaction that produced the event committed."""
    deliver_webhook_task.apply_async(
        kwargs={"webhook_id": webhook_id, "payload": payload},
        queue=dify_config.STAFFOS_MANAGED_TURN_QUEUE,
    )


def dispatch_turn(*, tenant_id: str, session_id: str, turn_id: str) -> None:
    """Queue one turn. Call this only after the transaction that created it has committed."""
    run_managed_turn_task.apply_async(
        kwargs={"tenant_id": tenant_id, "session_id": session_id, "turn_id": turn_id},
        queue=dify_config.STAFFOS_MANAGED_TURN_QUEUE,
    )
    logger.info("queued managed turn %s for session %s", turn_id, session_id)


__all__ = [
    "deliver_webhook_task",
    "dispatch_turn",
    "dispatch_webhook",
    "poll_managed_triggers_task",
    "run_managed_turn_task",
    "sweep_managed_turns_task",
]
