"""Signing and sending session notifications to a tenant's endpoint.

A webhook here is a *notification*, not a transport. It says "session X reached state Y at
cursor N"; the event ledger says what actually happened, and a receiver that missed a delivery
gets everything back from ``GET .../sessions/X/events?after=N-1``. That division is what lets
this stay small: building at-least-once delivery with a per-endpoint outbox, retry ledger and
replay endpoint would be re-implementing the ledger the API already exposes.

**Only status changes are delivered.** Every token and every tool call a session emits is in the
ledger, and a webhook that fired on each of them would be a stream, not a notification -- it
would also mean a slow receiver could throttle the agent. What a consumer actually waits for is
"my job finished, and here is why it stopped", and that is exactly the set below.

**Signing follows the convention Stripe made standard**, because a receiver written against any
of the systems that copied it can verify these without new code:

    X-StaffOS-Signature: t=<unix seconds>,v1=<hex hmac-sha256 of "<t>.<body>">

The timestamp is inside the signed string, so replaying a captured delivery cannot be made to
look fresh -- a receiver rejects a ``t`` outside its tolerance and the signature cannot be
recomputed for a new one without the secret.

**Delivery is dispatched after the transaction commits**, like every other queued thing in this
package: a receiver that is told a session went idle and then reads an uncommitted session gets
a 404 for something it was just told about.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from .models import ManagedWebhook

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "X-StaffOS-Signature"

#: The session-level transitions worth waking somebody up for. A webhook may subscribe to a
#: subset; subscribing to anything outside this set is refused rather than silently never firing.
DELIVERABLE_EVENTS = (
    "session.status_running",
    "session.status_idle",
    "session.status_terminated",
    "session.error",
)

#: Bytes of secret. Same reasoning as the API token's: 256 bits of CSPRNG output, so the only
#: way to forge a signature is to have the key.
_SECRET_BYTES = 32


def generate_secret() -> str:
    return "evws-" + secrets.token_urlsafe(_SECRET_BYTES)


def signature(*, secret: str, timestamp: int, body: str) -> str:
    """The value of ``X-StaffOS-Signature`` for one delivery."""
    digest = hmac.new(secret.encode("utf-8"), f"{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def serialize(payload: dict[str, Any]) -> str:
    """Render the body exactly once, so what is signed is byte-for-byte what is sent.

    Re-serializing between signing and sending is the classic way to ship a signature nobody can
    verify: key order, separators and unicode escaping all have to survive, and the only way to
    guarantee that is not to do it twice.
    """
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def subscribers(session: Session, *, tenant_id: str, event_type: str) -> Sequence[ManagedWebhook]:
    """The tenant's enabled webhooks that want this event type.

    An empty ``event_types`` means every deliverable type. That is the useful default: a webhook
    added to watch jobs finish should not stop working when a new session state is introduced.
    """
    if event_type not in DELIVERABLE_EVENTS:
        return []

    rows = session.scalars(
        sa.select(ManagedWebhook).where(
            ManagedWebhook.tenant_id == tenant_id,
            ManagedWebhook.enabled.is_(True),
        )
    ).all()
    return [row for row in rows if not row.event_types or event_type in row.event_types]


def payload_for(*, session_id: str, tenant_id: str, event: Any) -> dict[str, Any]:
    """What a receiver gets, from one ``AppendedEvent``.

    ``seq`` is the same cursor the event listing and the SSE stream use, so "I got a webhook, now
    tell me everything up to it" is one request with a number the receiver already holds. There
    is no timestamp in the body on purpose: the signature already carries one, and a second time
    that means something slightly different is a thing receivers get wrong.
    """
    return {
        "object": "event_notification",
        "tenant_id": tenant_id,
        "session_id": session_id,
        "seq": event.seq,
        "type": event.type,
        "data": event.data,
    }


def notify(*, tenant_id: str, session_id: str, events: Sequence[Any]) -> int:
    """Queue a delivery per (webhook, deliverable event). Call this only after the commit.

    Returns how many deliveries were queued, which is what the callers log. Failures to *queue*
    are swallowed with a log line on purpose: a broker that is down must not turn a finished turn
    into a failed one, and the ledger still has the event the notification was about.
    """
    from core.db.session_factory import session_factory

    from .tasks import dispatch_webhook

    queued = 0
    try:
        with session_factory.create_session() as session:
            for event in events:
                if event is None or event.type not in DELIVERABLE_EVENTS:
                    continue
                for hook in subscribers(session, tenant_id=tenant_id, event_type=str(event.type)):
                    dispatch_webhook(
                        webhook_id=hook.id,
                        payload=payload_for(session_id=session_id, tenant_id=tenant_id, event=event),
                    )
                    queued += 1
    except Exception:
        logger.exception("could not queue webhook deliveries for session %s", session_id)
    return queued


__all__ = [
    "DELIVERABLE_EVENTS",
    "SIGNATURE_HEADER",
    "generate_secret",
    "notify",
    "payload_for",
    "serialize",
    "signature",
    "subscribers",
]
