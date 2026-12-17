"""Transaction and serialization boundary between HTTP and the session service.

Controllers call this and nothing else. Two reasons it exists rather than letting the controller
open its own session:

**Dispatch must happen after commit.** ``send_events`` writes the turn row and then queues it;
a worker that claims the turn before the commit lands sees a session that does not exist yet.
Putting the ordering here means it is right once instead of right in every caller.

**Controllers stay free of SQLAlchemy.** ``scripts/lint_controller_sqlalchemy.py`` enforces
that, and the reason behind the rule applies here: a request handler is a bad place to test a
state machine from.

Serialization is deliberately explicit rather than reflective. These dicts are the public wire
shape; a change to a column should not silently change the API, and dumping the ORM row would
make exactly that happen -- ``last_snapshot`` in particular is an internal resume blob that must
never reach a client.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC
from typing import Any

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now

from . import token_service
from .environment_service import ManagedEnvironmentService
from .models import (
    ManagedEnvironment,
    ManagedSession,
    ManagedSessionEvent,
    ManagedSessionStatus,
    ManagedToken,
    ManagedTrigger,
    ManagedWebhook,
)
from .session_service import ManagedSessionService
from .tasks import dispatch_turn
from .trigger_service import ManagedTriggerService
from .webhook_service import ManagedWebhookService
from .webhooks import DELIVERABLE_EVENTS
from .webhooks import notify as notify_webhooks


def _iso(value: Any) -> str | None:
    """Serialize a stored timestamp as an unambiguous UTC instant.

    Every datetime column on these models is naive UTC (``naive_utc_now``). Handing that to
    ``isoformat()`` unchanged produces ``2026-09-16T06:10:15`` -- a wall-clock reading with no
    zone, which every client is then free to guess at. JavaScript's ``new Date()`` guesses
    *local*, so a browser in UTC+8 reads a token minted a minute ago as eight hours old, and an
    expiry check made against it is wrong by the same offset.

    Stamping UTC costs six characters and removes the guess.
    """
    return value.replace(tzinfo=UTC).isoformat() if value is not None else None


def environment_to_dict(environment: ManagedEnvironment) -> dict[str, Any]:
    """The public shape of an environment resource."""
    return {
        "id": environment.id,
        "object": "environment",
        "name": environment.name,
        "description": environment.description,
        "config": environment.config or {},
        "metadata": environment.environment_metadata or {},
        "archived_at": _iso(environment.archived_at),
        "created_at": _iso(environment.created_at),
        "updated_at": _iso(environment.updated_at),
    }


def trigger_to_dict(trigger: ManagedTrigger) -> dict[str, Any]:
    """The public shape of a trigger resource.

    ``enabled`` is derived rather than stored: the switch lives in ``next_run_at`` (null means
    off) so that a disabled trigger cannot be picked up by the poller whatever else is wrong with
    the query. A client should not have to know that, so it reads a boolean.
    """
    return {
        "id": trigger.id,
        "object": "trigger",
        "name": trigger.name,
        "agent": {"id": trigger.agent_id, "config_version_id": trigger.agent_config_version_id},
        "environment_id": trigger.environment_id,
        "cron_expression": trigger.cron_expression,
        "timezone": trigger.timezone,
        "events": trigger.events or [],
        "budget": trigger.budget,
        "metadata": trigger.session_metadata or {},
        "enabled": trigger.next_run_at is not None,
        "next_run_at": _iso(trigger.next_run_at),
        "last_run_at": _iso(trigger.last_run_at),
        "last_session_id": trigger.last_session_id,
        "last_error": trigger.last_error,
        "created_at": _iso(trigger.created_at),
        "updated_at": _iso(trigger.updated_at),
    }


def webhook_to_dict(hook: ManagedWebhook) -> dict[str, Any]:
    """The public shape of a webhook resource. Never carries the signing secret.

    ``ManagedWebhooksApi.create`` adds it once, on top of this. Keeping it out of the shared
    serializer is what stops a later endpoint from leaking the key by reusing this.
    """
    return {
        "id": hook.id,
        "object": "webhook",
        "name": hook.name,
        "url": hook.url,
        "event_types": hook.event_types or list(DELIVERABLE_EVENTS),
        "enabled": hook.enabled,
        "last_delivered_at": _iso(hook.last_delivered_at),
        "last_status": hook.last_status,
        "last_error": hook.last_error,
        "created_at": _iso(hook.created_at),
        "updated_at": _iso(hook.updated_at),
    }


def token_to_dict(token: ManagedToken) -> dict[str, Any]:
    """The public shape of a token resource. Never carries the secret.

    ``ManagedTokensApi.create`` adds a ``token`` key on top of this, once. Keeping the secret out
    of the shared serializer is what stops a later endpoint from leaking it by reusing this.
    """
    return {
        "id": token.id,
        "object": "token",
        "name": token.name,
        "prefix": token.token_prefix,
        "created_by": token.created_by,
        "last_used_at": _iso(token.last_used_at),
        "expires_at": _iso(token.expires_at),
        "revoked_at": _iso(token.revoked_at),
        "created_at": _iso(token.created_at),
    }


def session_to_dict(managed: ManagedSession) -> dict[str, Any]:
    """The public shape of a session resource."""
    return {
        "id": managed.id,
        "object": "session",
        "agent": {
            "id": managed.agent_id,
            "version_id": managed.agent_config_version_id,
            "version_kind": managed.agent_config_version_kind,
        },
        "environment_id": managed.environment_id,
        "status": str(managed.status),
        "stop_reason": managed.stop_reason,
        "title": managed.title,
        "metadata": managed.session_metadata or {},
        "budget": managed.budget,
        "usage": managed.usage or {},
        "event_seq": managed.event_seq,
        "archived_at": _iso(managed.archived_at),
        "created_at": _iso(managed.created_at),
        "updated_at": _iso(managed.updated_at),
    }


def event_to_dict(event: ManagedSessionEvent) -> dict[str, Any]:
    """The public shape of one event. ``seq`` is the cursor clients page and resume with."""
    payload: dict[str, Any] = {
        "id": event.id,
        "seq": event.seq,
        "type": event.type,
        "created_at": _iso(event.created_at),
    }
    if event.run_id:
        payload["run_id"] = event.run_id
    if event.data:
        payload.update(event.data)
    return payload


class ManagedAgentsApi:
    """One call per endpoint. Each owns its transaction."""

    # ------------------------------------------------------------------ write

    @staticmethod
    def create_session(
        *,
        tenant_id: str,
        agent_id: str,
        agent_config_version_id: str | None = None,
        environment_id: str | None = None,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        initial_events: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Create a session, optionally starting it in the same call.

        ``initial_events`` collapses create-then-send into one round trip, matching Claude
        Managed Agents. Validation is all-or-nothing across both halves: if an initial event is
        rejected the session is not created either, so a caller never has to clean up a session
        that exists but never started.
        """
        turn: tuple[str, str] | None = None
        appended: tuple[Any, ...] = ()
        with session_factory.create_session() as session:
            managed = ManagedSessionService.create(
                session=session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                agent_config_version_id=agent_config_version_id,
                environment_id=environment_id,
                title=title,
                metadata=metadata,
                budget=budget,
            )
            if initial_events:
                result = ManagedSessionService.send_events(
                    session=session,
                    tenant_id=tenant_id,
                    session_id=managed.id,
                    events=list(initial_events),
                )
                appended = result.events
                if result.turn_id is not None:
                    turn = (managed.id, result.turn_id)
            payload = session_to_dict(managed)
            session.commit()

        if turn is not None:
            dispatch_turn(tenant_id=tenant_id, session_id=turn[0], turn_id=turn[1])
        # After commit, like the dispatch above and for the same reason: a receiver told that a
        # session started and then reading an uncommitted session gets a 404 for something it
        # was just told about.
        notify_webhooks(tenant_id=tenant_id, session_id=payload["id"], events=appended)
        return payload

    @staticmethod
    def send_events(*, tenant_id: str, session_id: str, events: Sequence[dict[str, Any]]) -> dict[str, Any]:
        turn_id: str | None = None
        with session_factory.create_session() as session:
            result = ManagedSessionService.send_events(
                session=session, tenant_id=tenant_id, session_id=session_id, events=list(events)
            )
            payload = {"events": [{"id": event.id, "seq": event.seq, "type": event.type} for event in result.events]}
            turn_id = result.turn_id
            appended = result.events
            session.commit()

        if turn_id is not None:
            dispatch_turn(tenant_id=tenant_id, session_id=session_id, turn_id=turn_id)
        notify_webhooks(tenant_id=tenant_id, session_id=session_id, events=appended)
        return payload

    @staticmethod
    def update_session(
        *,
        tenant_id: str,
        session_id: str,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        clear_budget: bool = False,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            managed, changed = ManagedSessionService.update(
                session=session,
                tenant_id=tenant_id,
                session_id=session_id,
                title=title,
                metadata=metadata,
                budget=budget,
                clear_budget=clear_budget,
            )
            if changed:
                from .events import ManagedEventType

                ManagedSessionService.append_event(
                    session=session,
                    managed=managed,
                    event_type=ManagedEventType.SESSION_UPDATED,
                    data=changed,
                )
            payload = session_to_dict(managed)
            session.commit()
        return payload

    @staticmethod
    def cancel_session(*, tenant_id: str, session_id: str) -> tuple[dict[str, Any], int]:
        """Request a stop. 202 while a turn was running, 200 when there was nothing to stop.

        The split matters to callers: 202 means "a turn is being torn down, watch the stream",
        200 means "nothing was running". Both are success -- a repeated cancel must not error.
        """
        with session_factory.create_session() as session:
            managed, was_running = ManagedSessionService.cancel(
                session=session, tenant_id=tenant_id, session_id=session_id
            )
            payload = {"id": managed.id, "status": "canceling" if was_running else str(managed.status)}
            session.commit()
        return payload, 202 if was_running else 200

    @staticmethod
    def archive_session(*, tenant_id: str, session_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            managed = ManagedSessionService.archive(session=session, tenant_id=tenant_id, session_id=session_id)
            payload = session_to_dict(managed)
            session.commit()
        return payload

    # ------------------------------------------------------------------- read

    @staticmethod
    def get_session(*, tenant_id: str, session_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            return session_to_dict(
                ManagedSessionService.get(session=session, tenant_id=tenant_id, session_id=session_id)
            )

    @staticmethod
    def list_sessions(
        *,
        tenant_id: str,
        agent_id: str | None = None,
        status: str | None = None,
        include_archived: bool = False,
        after: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        parsed_status = ManagedSessionStatus(status) if status else None
        with session_factory.create_session() as session:
            rows = ManagedSessionService.list(
                session=session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                status=parsed_status,
                include_archived=include_archived,
                after=after,
                limit=limit,
            )
            data = [session_to_dict(row) for row in rows]
        # The cursor is the last id of this page; absent when the page did not fill, which is
        # how a client knows to stop without issuing one more request that returns nothing.
        next_cursor = data[-1]["id"] if len(data) == limit else None
        return {"data": data, "next_cursor": next_cursor}

    @staticmethod
    def list_events(*, tenant_id: str, session_id: str, after: int = 0, limit: int | None = None) -> dict[str, Any]:
        resolved = limit or dify_config.STAFFOS_MANAGED_SESSION_EVENT_PAGE_SIZE
        with session_factory.create_session() as session:
            rows = ManagedSessionService.list_events(
                session=session, tenant_id=tenant_id, session_id=session_id, after=after, limit=resolved
            )
            data = [event_to_dict(row) for row in rows]
        return {"data": data, "next_cursor": data[-1]["seq"] if len(data) == resolved else None}

    # ----------------------------------------------------------------- stream

    @staticmethod
    def iter_events(
        *,
        tenant_id: str,
        session_id: str,
        after: int = 0,
        idle_timeout_seconds: float = 300.0,
        poll_interval_seconds: float = 0.5,
        sleep: Any = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield events from ``after`` onwards, waiting for new ones as they are written.

        Polling the ledger rather than subscribing to a broker is a deliberate first step. It
        makes the stream correct by construction -- the cursor is the same one the listing
        endpoint uses, so a dropped connection resumes exactly where it stopped, and there is no
        second delivery path that can disagree with the history. The cost is latency bounded by
        ``poll_interval_seconds``, which a push channel can later remove without changing this
        function's contract.

        The stream ends when the session is idle or terminated AND the caller has been shown
        every event up to that point. Ending on the status event alone would truncate anything
        written in the same transaction after it.
        """
        import time

        wait = sleep or time.sleep
        deadline = naive_utc_now().timestamp() + idle_timeout_seconds
        cursor = after

        while True:
            with session_factory.create_session() as session:
                managed = ManagedSessionService.get(session=session, tenant_id=tenant_id, session_id=session_id)
                status = managed.status
                highest = managed.event_seq
                rows = ManagedSessionService.list_events(
                    session=session, tenant_id=tenant_id, session_id=session_id, after=cursor, limit=200
                )
                batch = [event_to_dict(row) for row in rows]

            for event in batch:
                cursor = event["seq"]
                yield event

            if cursor >= highest and status in (
                ManagedSessionStatus.IDLE,
                ManagedSessionStatus.TERMINATED,
            ):
                return
            if batch:
                # Made progress, so the idle clock restarts: a long turn that keeps producing
                # events must not be cut off by a timeout meant for a silent one.
                deadline = naive_utc_now().timestamp() + idle_timeout_seconds
                continue
            if naive_utc_now().timestamp() >= deadline:
                return
            wait(poll_interval_seconds)


class ManagedEnvironmentsApi:
    """Environment endpoints. Same contract as ``ManagedAgentsApi``: one call, one transaction.

    Separate class rather than more methods on that one because the two resources have nothing
    to share -- no ordering rule, no queue, no stream. Folding them together would only make the
    session class's docstring stop describing it.
    """

    @staticmethod
    def create(
        *,
        tenant_id: str,
        name: str,
        config: dict[str, Any] | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            environment = ManagedEnvironmentService.create(
                session=session,
                tenant_id=tenant_id,
                name=name,
                config=config,
                description=description,
                metadata=metadata,
            )
            payload = environment_to_dict(environment)
            session.commit()
        return payload

    @staticmethod
    def policy() -> dict[str, Any]:
        """What this deployment will actually honour, so an editor can ask before it submits.

        ``validate_against_deployment`` already refuses a bad image or an unreachable host at
        write time, which is the right place for the *decision*. But a console that cannot read
        the same two settings can only offer free text and relay the 400 afterwards -- the author
        types a registry path, saves, and is told it is not one of the registered images without
        being told what is. Handing over the lists turns both fields into a choice.

        Not secret: these are deployment configuration, and anybody who can reach this endpoint
        can already create environments and discover both by trial. The bounds ride along because
        they are the other two things an editor has to know to stop somebody before the round
        trip rather than after it.
        """
        from .environment_spec import MAX_ALLOWED_HOSTS, MAX_SETUP_SCRIPT_BYTES, parse_host_list

        return {
            "object": "environment_policy",
            #: Empty means the deployment registered no images, so an environment cannot name
            #: one at all -- which is a different thing to say than "pick from this empty list".
            "images": sorted(parse_host_list(dify_config.STAFFOS_SANDBOX_IMAGE_ALLOWLIST)),
            #: Empty means egress is not restricted, so any host may be declared. See
            #: ``_check_hosts`` for why that is the shipped default rather than "refuse all".
            "egress_allowed_hosts": sorted(parse_host_list(dify_config.STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS)),
            "max_allowed_hosts": MAX_ALLOWED_HOSTS,
            "max_setup_script_bytes": MAX_SETUP_SCRIPT_BYTES,
        }

    @staticmethod
    def get(*, tenant_id: str, environment_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            return environment_to_dict(
                ManagedEnvironmentService.get(session=session, tenant_id=tenant_id, environment_id=environment_id)
            )

    @staticmethod
    def list(
        *,
        tenant_id: str,
        include_archived: bool = False,
        after: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            rows = ManagedEnvironmentService.list(
                session=session,
                tenant_id=tenant_id,
                include_archived=include_archived,
                after=after,
                limit=limit,
            )
            data = [environment_to_dict(row) for row in rows]
        return {"data": data, "next_cursor": data[-1]["id"] if len(data) == limit else None}

    @staticmethod
    def update(
        *,
        tenant_id: str,
        environment_id: str,
        name: str | None = None,
        description: str | None = None,
        config: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            environment = ManagedEnvironmentService.update(
                session=session,
                tenant_id=tenant_id,
                environment_id=environment_id,
                name=name,
                description=description,
                config=config,
                metadata=metadata,
            )
            payload = environment_to_dict(environment)
            session.commit()
        return payload

    @staticmethod
    def archive(*, tenant_id: str, environment_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            environment = ManagedEnvironmentService.archive(
                session=session, tenant_id=tenant_id, environment_id=environment_id
            )
            payload = environment_to_dict(environment)
            session.commit()
        return payload


class ManagedTokensApi:
    """Token endpoints, plus the one call the public API's authentication makes per request.

    ``authenticate`` is here rather than in the controller for the same reason everything else
    is: the controller owns no database session. It is also the one method on any of these
    classes that is on the hot path of every public request, which is why the usage stamp it
    writes is throttled inside ``token_service`` rather than issued here.
    """

    @staticmethod
    def create(
        *,
        tenant_id: str,
        name: str,
        created_by: str | None = None,
        expires_in_days: int | None = None,
    ) -> dict[str, Any]:
        """Mint a token. The response carries the plaintext; nothing else ever will."""
        with session_factory.create_session() as session:
            token, plaintext = token_service.mint(
                session,
                tenant_id=tenant_id,
                name=name,
                created_by=created_by,
                expires_in_days=expires_in_days,
            )
            payload = token_to_dict(token) | {"token": plaintext}
            session.commit()
        return payload

    @staticmethod
    def list(*, tenant_id: str, include_revoked: bool = False) -> dict[str, Any]:
        with session_factory.create_session() as session:
            rows = token_service.list_tokens(session, tenant_id=tenant_id, include_revoked=include_revoked)
            return {"data": [token_to_dict(row) for row in rows]}

    @staticmethod
    def revoke(*, tenant_id: str, token_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            token = token_service.revoke(session, tenant_id=tenant_id, token_id=token_id)
            payload = token_to_dict(token)
            session.commit()
        return payload

    @staticmethod
    def authenticate(*, plaintext: str) -> str:
        """Resolve a presented token to the tenant it grants, or raise ``InvalidTokenError``.

        Returns the tenant id alone. The row is not handed back because nothing downstream has
        any business reading it -- a caller holding the ORM object outside this session would be
        reading a detached row, and a caller wanting per-token behaviour should wait until there
        is a scope column that means something.
        """
        with session_factory.create_session() as session:
            token = token_service.authenticate(session, plaintext)
            tenant_id = token.tenant_id
            token_service.touch(session, token)
            session.commit()
        return tenant_id


class ManagedTriggersApi:
    """Trigger endpoints. One call, one transaction, like the rest."""

    @staticmethod
    def create(
        *,
        tenant_id: str,
        name: str,
        agent_id: str,
        cron_expression: str,
        events: Any,
        timezone: str = "UTC",
        agent_config_version_id: str | None = None,
        environment_id: str | None = None,
        budget: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            trigger = ManagedTriggerService.create(
                session=session,
                tenant_id=tenant_id,
                name=name,
                agent_id=agent_id,
                cron_expression=cron_expression,
                events=events,
                timezone=timezone,
                agent_config_version_id=agent_config_version_id,
                environment_id=environment_id,
                budget=budget,
                metadata=metadata,
                enabled=enabled,
            )
            payload = trigger_to_dict(trigger)
            session.commit()
        return payload

    @staticmethod
    def get(*, tenant_id: str, trigger_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            return trigger_to_dict(
                ManagedTriggerService.get(session=session, tenant_id=tenant_id, trigger_id=trigger_id)
            )

    @staticmethod
    def list(*, tenant_id: str, after: str | None = None, limit: int = 20) -> dict[str, Any]:
        with session_factory.create_session() as session:
            rows = ManagedTriggerService.list(session=session, tenant_id=tenant_id, after=after, limit=limit)
            data = [trigger_to_dict(row) for row in rows]
        return {"data": data, "next_cursor": data[-1]["id"] if len(data) == limit else None}

    @staticmethod
    def update(
        *,
        tenant_id: str,
        trigger_id: str,
        name: str | None = None,
        cron_expression: str | None = None,
        timezone: str | None = None,
        events: Any = None,
        budget: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            trigger = ManagedTriggerService.update(
                session=session,
                tenant_id=tenant_id,
                trigger_id=trigger_id,
                name=name,
                cron_expression=cron_expression,
                timezone=timezone,
                events=events,
                budget=budget,
                metadata=metadata,
                enabled=enabled,
            )
            payload = trigger_to_dict(trigger)
            session.commit()
        return payload

    @staticmethod
    def delete(*, tenant_id: str, trigger_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            ManagedTriggerService.delete(session=session, tenant_id=tenant_id, trigger_id=trigger_id)
            session.commit()
        return {"id": trigger_id, "object": "trigger", "deleted": True}


class ManagedWebhooksApi:
    """Webhook endpoints. Console-only -- see ``ManagedWebhook`` for why a public-API token
    must not be able to point a signed feed at an endpoint of its own choosing."""

    @staticmethod
    def create(*, tenant_id: str, name: str, url: str, event_types: Any = None) -> dict[str, Any]:
        """Register an endpoint. The response carries the signing secret; nothing else ever will."""
        with session_factory.create_session() as session:
            hook, secret = ManagedWebhookService.create(
                session=session, tenant_id=tenant_id, name=name, url=url, event_types=event_types
            )
            payload = webhook_to_dict(hook) | {"secret": secret}
            session.commit()
        return payload

    @staticmethod
    def get(*, tenant_id: str, webhook_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            return webhook_to_dict(
                ManagedWebhookService.get(session=session, tenant_id=tenant_id, webhook_id=webhook_id)
            )

    @staticmethod
    def list(*, tenant_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            rows = ManagedWebhookService.list(session=session, tenant_id=tenant_id)
            return {"data": [webhook_to_dict(row) for row in rows]}

    @staticmethod
    def update(
        *,
        tenant_id: str,
        webhook_id: str,
        name: str | None = None,
        url: str | None = None,
        event_types: Any = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            hook = ManagedWebhookService.update(
                session=session,
                tenant_id=tenant_id,
                webhook_id=webhook_id,
                name=name,
                url=url,
                event_types=event_types,
                enabled=enabled,
            )
            payload = webhook_to_dict(hook)
            session.commit()
        return payload

    @staticmethod
    def delete(*, tenant_id: str, webhook_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            ManagedWebhookService.delete(session=session, tenant_id=tenant_id, webhook_id=webhook_id)
            session.commit()
        return {"id": webhook_id, "object": "webhook", "deleted": True}


__all__ = [
    "ManagedAgentsApi",
    "ManagedEnvironmentsApi",
    "ManagedTokensApi",
    "ManagedTriggersApi",
    "ManagedWebhooksApi",
    "environment_to_dict",
    "event_to_dict",
    "session_to_dict",
    "token_to_dict",
    "trigger_to_dict",
    "webhook_to_dict",
]
