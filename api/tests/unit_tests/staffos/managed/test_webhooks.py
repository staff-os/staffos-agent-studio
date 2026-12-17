"""Outbound webhooks: what gets signed, who gets told, and what is never sent.

The signature is the whole security story of this feature, so it gets checked the way a receiver
would check it -- by recomputing it from the documented rule rather than from the code that
produced it. Everything else is about *not* sending: not the secret, not every event, not to a
webhook somebody switched off.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from staffos.managed import webhooks
from staffos.managed.api_service import ManagedWebhooksApi, webhook_to_dict
from staffos.managed.errors import InvalidWebhookError, WebhookNotFoundError
from staffos.managed.webhook_service import ManagedWebhookService

OTHER_TENANT = str(uuid4())


@pytest.fixture
def tenant() -> str:
    return str(uuid4())


@dataclass(frozen=True)
class _Event:
    """Shaped like ``session_service.AppendedEvent``, which is what the callers pass."""

    seq: int
    type: str
    data: object = None
    id: str = "evt"
    run_id: str | None = None


# ------------------------------------------------------------------ signing


def test_the_signature_is_what_a_receiver_would_compute() -> None:
    """Recomputed from the documented rule, not from the function under test."""
    body = webhooks.serialize({"b": 2, "a": 1})
    value = webhooks.signature(secret="s3cr3t", timestamp=1700000000, body=body)

    expected = hmac.new(b"s3cr3t", f"1700000000.{body}".encode(), hashlib.sha256).hexdigest()
    assert value == f"t=1700000000,v1={expected}"


def test_the_timestamp_is_inside_what_is_signed() -> None:
    """Otherwise a captured delivery can be replayed with a fresh-looking t."""
    body = webhooks.serialize({"a": 1})
    first = webhooks.signature(secret="s", timestamp=1, body=body)
    second = webhooks.signature(secret="s", timestamp=2, body=body)
    assert first.split("v1=")[1] != second.split("v1=")[1]


def test_the_body_serializes_to_the_same_bytes_every_time() -> None:
    """Re-serializing between signing and sending is how a signature becomes unverifiable."""
    payload = {"z": 1, "a": {"n": "é", "m": 2}}
    assert webhooks.serialize(payload) == webhooks.serialize(dict(reversed(list(payload.items()))))
    # Round-trips, so a receiver parsing it gets what was meant.
    assert json.loads(webhooks.serialize(payload)) == payload


def test_two_secrets_are_never_the_same() -> None:
    assert len({webhooks.generate_secret() for _ in range(20)}) == 20


# ------------------------------------------------------------- what is sent


def test_the_payload_carries_the_cursor_a_receiver_can_replay_from() -> None:
    payload = webhooks.payload_for(
        session_id="sess", tenant_id="tnt", event=_Event(seq=41, type="session.status_idle", data={"x": 1})
    )
    assert payload == {
        "object": "event_notification",
        "tenant_id": "tnt",
        "session_id": "sess",
        "seq": 41,
        "type": "session.status_idle",
        "data": {"x": 1},
    }


def test_only_status_changes_are_deliverable() -> None:
    """A webhook per token would be a stream, and a slow receiver could throttle the agent."""
    assert "agent.message" not in webhooks.DELIVERABLE_EVENTS
    assert "session.usage" not in webhooks.DELIVERABLE_EVENTS
    assert "session.status_idle" in webhooks.DELIVERABLE_EVENTS


# ----------------------------------------------------------- who gets told


def _hook(session: Session, tenant: str, **overrides):
    kwargs = {"name": "ops", "url": "https://example.test/hook"}
    kwargs.update(overrides)
    hook, secret = ManagedWebhookService.create(session=session, tenant_id=tenant, **kwargs)
    session.commit()
    return hook, secret


def test_an_endpoint_with_no_filter_wants_everything(sqlite_session: Session, tenant: str) -> None:
    """A webhook watching jobs finish should not go quiet when a new session state appears."""
    hook, _ = _hook(sqlite_session, tenant)
    for event_type in webhooks.DELIVERABLE_EVENTS:
        found = webhooks.subscribers(sqlite_session, tenant_id=tenant, event_type=event_type)
        assert [row.id for row in found] == [hook.id]


def test_a_filter_is_honoured(sqlite_session: Session, tenant: str) -> None:
    hook, _ = _hook(sqlite_session, tenant, event_types=["session.status_idle"])

    assert [
        row.id for row in webhooks.subscribers(sqlite_session, tenant_id=tenant, event_type="session.status_idle")
    ] == [hook.id]
    assert webhooks.subscribers(sqlite_session, tenant_id=tenant, event_type="session.error") == []


def test_a_disabled_endpoint_is_not_a_subscriber(sqlite_session: Session, tenant: str) -> None:
    hook, _ = _hook(sqlite_session, tenant)
    ManagedWebhookService.update(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id, enabled=False)
    sqlite_session.commit()

    assert webhooks.subscribers(sqlite_session, tenant_id=tenant, event_type="session.status_idle") == []


def test_one_tenants_endpoints_never_hear_about_anothers_sessions(sqlite_session: Session, tenant: str) -> None:
    _hook(sqlite_session, tenant)
    assert webhooks.subscribers(sqlite_session, tenant_id=OTHER_TENANT, event_type="session.status_idle") == []


def test_an_event_this_surface_never_sends_has_no_subscribers(sqlite_session: Session, tenant: str) -> None:
    _hook(sqlite_session, tenant)
    assert webhooks.subscribers(sqlite_session, tenant_id=tenant, event_type="agent.message") == []


def test_notify_queues_one_delivery_per_endpoint_and_deliverable_event(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hook(sqlite_session, tenant, name="first")
    _hook(sqlite_session, tenant, name="second")

    queued: list[dict] = []
    monkeypatch.setattr("staffos.managed.tasks.dispatch_webhook", lambda **kwargs: queued.append(kwargs))

    sent = webhooks.notify(
        tenant_id=tenant,
        session_id="sess",
        events=[
            _Event(seq=1, type="agent.message"),
            _Event(seq=2, type="session.status_idle"),
        ],
    )

    assert sent == 2  # two endpoints, one deliverable event
    assert {item["payload"]["seq"] for item in queued} == {2}


def test_a_broker_that_is_down_does_not_fail_the_turn(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The event is in the ledger either way; a failed notification must not undo a finished turn."""
    _hook(sqlite_session, tenant)

    def broker_is_down(**_):
        raise ConnectionError("no broker")

    monkeypatch.setattr("staffos.managed.tasks.dispatch_webhook", broker_is_down)

    assert webhooks.notify(tenant_id=tenant, session_id="s", events=[_Event(seq=1, type="session.error")]) == 0


# ------------------------------------------------------------------- the rows


def test_the_secret_is_returned_once_and_never_again(tenant: str) -> None:
    created = ManagedWebhooksApi.create(tenant_id=tenant, name="ops", url="https://example.test/hook")
    assert created["secret"].startswith("evws-")

    listed = ManagedWebhooksApi.list(tenant_id=tenant)["data"]
    assert created["secret"] not in str(listed)


def test_the_serialized_shape_carries_no_secret(sqlite_session: Session, tenant: str) -> None:
    hook, secret = _hook(sqlite_session, tenant)
    assert secret not in str(webhook_to_dict(hook))


def test_a_listing_shows_the_full_event_set_when_nothing_was_filtered(sqlite_session: Session, tenant: str) -> None:
    """A client should not have to know that null means everything."""
    hook, _ = _hook(sqlite_session, tenant)
    assert webhook_to_dict(hook)["event_types"] == list(webhooks.DELIVERABLE_EVENTS)


@pytest.mark.parametrize("url", ["", "   ", "ftp://example.test/x", "example.test/x", "https://"])
def test_a_url_that_cannot_be_posted_to_is_refused(sqlite_session: Session, tenant: str, url: str) -> None:
    with pytest.raises(InvalidWebhookError):
        _hook(sqlite_session, tenant, url=url)


def test_subscribing_to_an_event_that_is_never_sent_is_refused(sqlite_session: Session, tenant: str) -> None:
    """Stored, it would look like a filter and behave like a dead webhook."""
    with pytest.raises(InvalidWebhookError):
        _hook(sqlite_session, tenant, event_types=["agent.message"])


def test_an_endpoint_belongs_to_one_tenant(sqlite_session: Session, tenant: str) -> None:
    hook, _ = _hook(sqlite_session, tenant)
    with pytest.raises(WebhookNotFoundError):
        ManagedWebhookService.get(session=sqlite_session, tenant_id=OTHER_TENANT, webhook_id=hook.id)


def test_deleting_an_endpoint_removes_it(sqlite_session: Session, tenant: str) -> None:
    hook, _ = _hook(sqlite_session, tenant)
    ManagedWebhookService.delete(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id)
    sqlite_session.commit()

    with pytest.raises(WebhookNotFoundError):
        ManagedWebhookService.get(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id)


# -------------------------------------------------------------- the delivery


def test_a_delivery_signs_exactly_the_bytes_it_sends(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook, secret = _hook(sqlite_session, tenant)
    sent: dict = {}

    class _Response:
        status_code = 200

    def fake_post(url, *, content, headers, timeout):
        sent.update(url=url, content=content, headers=headers, timeout=timeout)
        return _Response()

    monkeypatch.setattr("httpx.post", fake_post)

    payload = {"object": "event_notification", "seq": 7}
    ManagedWebhookService.deliver(webhook_id=hook.id, payload=payload, now=1700000000)

    body = sent["content"].decode("utf-8")
    assert sent["headers"][webhooks.SIGNATURE_HEADER] == webhooks.signature(
        secret=secret, timestamp=1700000000, body=body
    )
    assert json.loads(body) == payload


def test_a_rejected_delivery_records_why_and_then_raises(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row has to say what happened even after the retries are exhausted."""
    hook, _ = _hook(sqlite_session, tenant)

    class _Response:
        status_code = 503

    monkeypatch.setattr("httpx.post", lambda *_a, **_k: _Response())

    with pytest.raises(RuntimeError):
        ManagedWebhookService.deliver(webhook_id=hook.id, payload={"seq": 1})

    sqlite_session.expire_all()
    fresh = ManagedWebhookService.get(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id)
    assert fresh.last_status == 503
    assert "503" in (fresh.last_error or "")


def test_a_connection_failure_is_recorded_too(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook, _ = _hook(sqlite_session, tenant)

    def refuse(*_a, **_k):
        raise ConnectionError("connection refused")

    monkeypatch.setattr("httpx.post", refuse)

    with pytest.raises(RuntimeError):
        ManagedWebhookService.deliver(webhook_id=hook.id, payload={"seq": 1})

    sqlite_session.expire_all()
    fresh = ManagedWebhookService.get(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id)
    assert "connection refused" in (fresh.last_error or "")


def test_an_endpoint_switched_off_between_queueing_and_delivery_is_skipped(
    sqlite_session: Session, tenant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator's most recent instruction is the one to obey, not the one at queue time."""
    hook, _ = _hook(sqlite_session, tenant)
    ManagedWebhookService.update(session=sqlite_session, tenant_id=tenant, webhook_id=hook.id, enabled=False)
    sqlite_session.commit()

    def must_not_be_called(*_a, **_k):
        raise AssertionError("delivered to a disabled endpoint")

    monkeypatch.setattr("httpx.post", must_not_be_called)

    assert ManagedWebhookService.deliver(webhook_id=hook.id, payload={"seq": 1}) == 0


def test_a_deleted_endpoint_is_skipped_rather_than_erroring(monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_be_called(*_a, **_k):
        raise AssertionError("delivered to a webhook that is gone")

    monkeypatch.setattr("httpx.post", must_not_be_called)

    assert ManagedWebhookService.deliver(webhook_id=str(uuid4()), payload={"seq": 1}) == 0
