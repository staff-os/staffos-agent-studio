"""CRUD for webhook endpoints, and the send itself.

Split from ``webhooks.py`` the same way ``session_service`` is split from ``events``: that module
knows the wire format -- what gets signed, what a payload looks like, which events are worth
sending -- and this one knows the rows and the HTTP call. A test of the signature should not need
a database, and a test of the delivery should not need to re-derive the signature.

**The URL is checked at write time, and the check is narrow on purpose.** It has to be http or
https and it has to have a host, because anything else is a typo rather than a policy question.
It is deliberately *not* an SSRF filter: this deployment's egress is controlled at the proxy (see
the design's §5.6), and a blocklist of private ranges here would be both incomplete and
misleading about where the actual boundary is.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse

import httpx
import sqlalchemy as sa
from sqlalchemy.orm import Session

from configs import dify_config
from libs.datetime_utils import naive_utc_now

from .errors import InvalidWebhookError, WebhookNotFoundError
from .models import ManagedWebhook
from .webhooks import DELIVERABLE_EVENTS, SIGNATURE_HEADER, generate_secret, serialize, signature

logger = logging.getLogger(__name__)


def _validated_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidWebhookError("the url must be an absolute http or https url")
    return url.strip()


def _validated_event_types(event_types: Any) -> list[str] | None:
    """``None`` or empty means every deliverable type; anything else must be a subset of them.

    A subscription to a type this surface never sends is refused rather than stored: it would
    look like a working filter and behave like a disabled webhook, and the difference would only
    show up as "we never got any calls".
    """
    if not event_types:
        return None
    if not isinstance(event_types, list):
        raise InvalidWebhookError("event_types must be a list")
    unknown = [item for item in event_types if item not in DELIVERABLE_EVENTS]
    if unknown:
        raise InvalidWebhookError(f"not deliverable: {', '.join(map(str, unknown))}")
    return list(dict.fromkeys(event_types))


class ManagedWebhookService:
    @classmethod
    def create(
        cls,
        *,
        session: Session,
        tenant_id: str,
        name: str,
        url: str,
        event_types: Any = None,
    ) -> tuple[ManagedWebhook, str]:
        """Register an endpoint. Returns the row and the secret, which is returned only here."""
        secret = generate_secret()
        hook = ManagedWebhook(
            tenant_id=tenant_id,
            name=name,
            url=_validated_url(url),
            secret=secret,
            event_types=_validated_event_types(event_types),
            enabled=True,
        )
        session.add(hook)
        session.flush()
        return hook, secret

    @classmethod
    def get(cls, *, session: Session, tenant_id: str, webhook_id: str) -> ManagedWebhook:
        hook = session.scalar(
            sa.select(ManagedWebhook).where(
                ManagedWebhook.id == webhook_id,
                ManagedWebhook.tenant_id == tenant_id,
            )
        )
        if hook is None:
            raise WebhookNotFoundError("webhook not found")
        return hook

    @classmethod
    def list(cls, *, session: Session, tenant_id: str) -> Sequence[ManagedWebhook]:
        return session.scalars(
            sa.select(ManagedWebhook)
            .where(ManagedWebhook.tenant_id == tenant_id)
            .order_by(ManagedWebhook.created_at.desc())
        ).all()

    @classmethod
    def update(
        cls,
        *,
        session: Session,
        tenant_id: str,
        webhook_id: str,
        name: str | None = None,
        url: str | None = None,
        event_types: Any = None,
        enabled: bool | None = None,
    ) -> ManagedWebhook:
        hook = cls.get(session=session, tenant_id=tenant_id, webhook_id=webhook_id)
        if name is not None:
            hook.name = name
        if url is not None:
            hook.url = _validated_url(url)
        if event_types is not None:
            hook.event_types = _validated_event_types(event_types)
        if enabled is not None:
            hook.enabled = enabled
        session.flush()
        return hook

    @classmethod
    def delete(cls, *, session: Session, tenant_id: str, webhook_id: str) -> None:
        hook = cls.get(session=session, tenant_id=tenant_id, webhook_id=webhook_id)
        session.delete(hook)
        session.flush()

    # ----------------------------------------------------------------- sending

    @classmethod
    def deliver(cls, *, webhook_id: str, payload: dict[str, Any], now: int | None = None) -> int:
        """POST one notification and record how it went. Raises so the task can retry.

        The body is rendered once and both signed and sent, because re-serializing between the
        two is the classic way to ship a signature the receiver cannot verify.

        The outcome is written in its own transaction *before* a failure is re-raised, so the row
        still says what happened after the retries are exhausted -- the alternative is an
        operator looking at a webhook that has never delivered and a row that never says why.
        """
        import time

        from core.db.session_factory import session_factory

        with session_factory.create_session() as session:
            hook = session.scalar(sa.select(ManagedWebhook).where(ManagedWebhook.id == webhook_id))
            if hook is None or not hook.enabled:
                # Deleted or switched off between queueing and delivery. Not an error: the
                # operator's most recent instruction is the one to obey.
                logger.info("skipping delivery to webhook %s: gone or disabled", webhook_id)
                return 0
            url, secret = hook.url, hook.secret

        body = serialize(payload)
        timestamp = now or int(time.time())
        status = 0
        failure: str | None = None
        try:
            response = httpx.post(
                url,
                content=body.encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    SIGNATURE_HEADER: signature(secret=secret, timestamp=timestamp, body=body),
                    "User-Agent": "staffos-managed-agents/1",
                },
                timeout=dify_config.STAFFOS_MANAGED_WEBHOOK_TIMEOUT_SECONDS,
            )
            status = response.status_code
            if status >= 400:
                failure = f"HTTP {status}"
        except Exception as exc:
            failure = f"{type(exc).__name__}: {exc}"

        with session_factory.create_session() as session:
            session.execute(
                sa.update(ManagedWebhook)
                .where(ManagedWebhook.id == webhook_id)
                .values(last_delivered_at=naive_utc_now(), last_status=status or None, last_error=failure)
            )
            session.commit()

        if failure:
            raise RuntimeError(f"webhook {webhook_id} delivery failed: {failure}")
        return status


__all__ = ["ManagedWebhookService"]
