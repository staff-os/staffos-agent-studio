"""Cron triggers: writing them down, and firing the ones that are due.

The scheduling vocabulary is the fork's existing one -- a 5-field cron expression plus an IANA
timezone, evaluated by ``libs.schedule_utils.calculate_next_run_at`` -- so there is one answer in
this codebase to "what does ``0 3 * * 1`` mean on 3 November", including the daylight-saving
edges nobody wants to re-derive.

**``next_run_at`` is both the schedule and the claim.** The poller advances it to the following
occurrence *and commits* before it creates anything. A crash between the two therefore costs one
missed firing; doing it the other way -- create, then advance -- would cost a firing loop, and a
loop of agent sessions is expensive in a way a missed run is not. ``SELECT ... FOR UPDATE SKIP
LOCKED`` on the same statement is what keeps two pollers from both claiming one row.

**Null ``next_run_at`` means disabled.** Putting the switch inside the due time rather than
beside it means a disabled trigger cannot be picked up however else the query is wrong. Enabling
recomputes from now, so a trigger that was off for a month fires once when it comes back rather
than catching up on every occurrence it slept through -- catch-up is almost never what a cron
means, and for an agent session it would be a bill.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from libs.schedule_utils import calculate_next_run_at

from .errors import InvalidTriggerError, TriggerNotFoundError
from .models import ManagedTrigger

logger = logging.getLogger(__name__)

#: How many due triggers one poller tick will claim. A ceiling rather than a target: it bounds
#: the damage if a thousand triggers come due together after an outage, and the next tick picks
#: up the rest.
POLL_BATCH_SIZE = 50


@dataclass
class FireReport:
    """What one poller tick did. Returned for logging and for the tests to assert on."""

    fired: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def _next_occurrence(cron_expression: str, timezone: str, *, base: datetime | None = None) -> datetime:
    """Validate the schedule by computing from it. A schedule that cannot be read cannot be saved.

    The tz juggling at both ends is not decoration. This package stores naive UTC (everything
    goes through ``naive_utc_now``), while ``calculate_next_run_at`` calls ``astimezone`` on
    whatever it is given -- and ``astimezone`` on a naive datetime reads it as *local* time. A
    naive UTC base would therefore be silently shifted by the host's offset, which on a UTC+8
    machine advances the schedule eight hours into the past and leaves the trigger permanently
    due. So: stamp UTC on the way in, strip it on the way out.
    """
    moment = base.replace(tzinfo=UTC) if base is not None and base.tzinfo is None else base
    try:
        return calculate_next_run_at(cron_expression, timezone, base_time=moment).replace(tzinfo=None)
    except Exception as exc:
        raise InvalidTriggerError(f"unusable schedule: {exc}") from exc


def _validated_events(events: Any) -> list[dict[str, Any]]:
    """A trigger with nothing to say would create an idle session and stop. That is a mistake."""
    if not isinstance(events, list) or not events:
        raise InvalidTriggerError("a trigger needs at least one event to send")
    if any(not isinstance(item, dict) for item in events):
        raise InvalidTriggerError("each event must be an object")
    if len(events) > 50:
        raise InvalidTriggerError("at most 50 events per trigger")
    return list(events)


class ManagedTriggerService:
    @classmethod
    def create(
        cls,
        *,
        session: Session,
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
    ) -> ManagedTrigger:
        trigger = ManagedTrigger(
            tenant_id=tenant_id,
            name=name,
            agent_id=agent_id,
            agent_config_version_id=agent_config_version_id,
            environment_id=environment_id,
            cron_expression=cron_expression.strip(),
            timezone=timezone,
            events=_validated_events(events),
            budget=budget,
            session_metadata=metadata,
            next_run_at=_next_occurrence(cron_expression, timezone) if enabled else None,
        )
        session.add(trigger)
        session.flush()
        return trigger

    @classmethod
    def get(cls, *, session: Session, tenant_id: str, trigger_id: str) -> ManagedTrigger:
        trigger = session.scalar(
            sa.select(ManagedTrigger).where(
                ManagedTrigger.id == trigger_id,
                ManagedTrigger.tenant_id == tenant_id,
            )
        )
        if trigger is None:
            raise TriggerNotFoundError("trigger not found")
        return trigger

    @classmethod
    def list(
        cls,
        *,
        session: Session,
        tenant_id: str,
        after: str | None = None,
        limit: int = 20,
    ) -> Sequence[ManagedTrigger]:
        query = sa.select(ManagedTrigger).where(ManagedTrigger.tenant_id == tenant_id)
        if after:
            query = query.where(ManagedTrigger.id < after)
        return session.scalars(query.order_by(ManagedTrigger.id.desc()).limit(limit)).all()

    @classmethod
    def update(
        cls,
        *,
        session: Session,
        tenant_id: str,
        trigger_id: str,
        name: str | None = None,
        cron_expression: str | None = None,
        timezone: str | None = None,
        events: Any = None,
        budget: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        enabled: bool | None = None,
    ) -> ManagedTrigger:
        """Change a trigger. Anything that affects *when* it fires recomputes the next occurrence.

        Recomputed from now, not from the previous due time: a caller who just changed the
        schedule means the new one, and carrying the old due time forward would fire once more on
        a rule they have already replaced.
        """
        trigger = cls.get(session=session, tenant_id=tenant_id, trigger_id=trigger_id)

        if name is not None:
            trigger.name = name
        if events is not None:
            trigger.events = _validated_events(events)
        if budget is not None:
            trigger.budget = budget
        if metadata is not None:
            trigger.session_metadata = metadata

        schedule_changed = cron_expression is not None or timezone is not None
        if cron_expression is not None:
            trigger.cron_expression = cron_expression.strip()
        if timezone is not None:
            trigger.timezone = timezone

        currently_enabled = trigger.next_run_at is not None
        should_be_enabled = currently_enabled if enabled is None else enabled

        if not should_be_enabled:
            trigger.next_run_at = None
        elif schedule_changed or not currently_enabled:
            trigger.next_run_at = _next_occurrence(trigger.cron_expression, trigger.timezone)

        session.flush()
        return trigger

    @classmethod
    def delete(cls, *, session: Session, tenant_id: str, trigger_id: str) -> None:
        """Remove a trigger. Unlike a session, there is nothing here worth keeping a tombstone for.

        The sessions it already created are untouched and keep their own history; the schedule
        itself carries no record of what happened, only of what was going to.
        """
        trigger = cls.get(session=session, tenant_id=tenant_id, trigger_id=trigger_id)
        session.delete(trigger)
        session.flush()

    # ------------------------------------------------------------------ poller

    @classmethod
    def claim_due(cls, *, session: Session, now: datetime | None = None, limit: int = POLL_BATCH_SIZE) -> list[dict]:
        """Take the due triggers and advance them, returning what to fire.

        Plain dicts rather than rows: the caller fires each one in its own transaction, and an
        ORM object from a session that has since closed is a trap waiting for the first attribute
        access. Everything the firing needs is copied out here.
        """
        moment = now or naive_utc_now()
        due = session.scalars(
            sa.select(ManagedTrigger)
            .where(ManagedTrigger.next_run_at.isnot(None), ManagedTrigger.next_run_at <= moment)
            .order_by(ManagedTrigger.next_run_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()

        claimed: list[dict] = []
        for trigger in due:
            try:
                trigger.next_run_at = _next_occurrence(trigger.cron_expression, trigger.timezone, base=moment)
            except InvalidTriggerError as exc:
                # A schedule that validated on write and does not now is not something to retry
                # every tick forever: disable it and say why on the row.
                trigger.next_run_at = None
                trigger.last_error = str(exc)
                logger.warning("disabled managed trigger %s: %s", trigger.id, exc)
                continue
            claimed.append(
                {
                    "id": trigger.id,
                    "tenant_id": trigger.tenant_id,
                    "agent_id": trigger.agent_id,
                    "agent_config_version_id": trigger.agent_config_version_id,
                    "environment_id": trigger.environment_id,
                    "name": trigger.name,
                    "events": list(trigger.events or []),
                    "budget": trigger.budget,
                    "metadata": trigger.session_metadata,
                }
            )
        return claimed

    @classmethod
    def record_outcome(
        cls,
        *,
        session: Session,
        trigger_id: str,
        session_id: str | None,
        error: str | None,
        now: datetime | None = None,
    ) -> None:
        """Write down what the firing produced, without touching the schedule.

        Deliberately not a conditional update on ``next_run_at``: the claim already moved it, and
        re-reading it here would race with an operator editing the schedule while the session was
        being created.
        """
        session.execute(
            sa.update(ManagedTrigger)
            .where(ManagedTrigger.id == trigger_id)
            .values(last_run_at=now or naive_utc_now(), last_session_id=session_id, last_error=error)
        )


def fire_due_triggers(*, now: datetime | None = None, limit: int = POLL_BATCH_SIZE, create=None) -> FireReport:
    """One poller tick: claim what is due, then create a session for each.

    The claim commits before any session is created, which is what bounds a crash to one missed
    firing. Each firing then gets its own transaction, so one agent that has been deleted cannot
    stop the other forty-nine triggers from running.
    """
    from core.db.session_factory import session_factory

    from .api_service import ManagedAgentsApi

    start = create or ManagedAgentsApi.create_session
    report = FireReport()

    with session_factory.create_session() as session:
        claimed = ManagedTriggerService.claim_due(session=session, now=now, limit=limit)
        session.commit()

    for trigger in claimed:
        created_id: str | None = None
        failure: str | None = None
        try:
            created = start(
                tenant_id=trigger["tenant_id"],
                agent_id=trigger["agent_id"],
                agent_config_version_id=trigger["agent_config_version_id"],
                environment_id=trigger["environment_id"],
                title=trigger["name"],
                metadata={**(trigger["metadata"] or {}), "trigger_id": trigger["id"]},
                budget=trigger["budget"],
                initial_events=trigger["events"],
            )
            created_id = created["id"]
            report.fired.append(trigger["id"])
        except Exception as exc:
            # Recorded on the row rather than raised: the next occurrence is already scheduled,
            # and an operator needs to be able to see *why* last night's run produced nothing.
            failure = f"{type(exc).__name__}: {exc}"
            report.failed.append(trigger["id"])
            logger.exception("managed trigger %s could not start a session", trigger["id"])

        with session_factory.create_session() as session:
            ManagedTriggerService.record_outcome(
                session=session, trigger_id=trigger["id"], session_id=created_id, error=failure
            )
            session.commit()

    if report.fired or report.failed:
        logger.info("managed triggers fired: %d ok, %d failed", len(report.fired), len(report.failed))
    return report


__all__ = [
    "POLL_BATCH_SIZE",
    "FireReport",
    "ManagedTriggerService",
    "fire_due_triggers",
]
