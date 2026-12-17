"""Cron triggers: when they fire, when they do not, and what a crash costs.

The expensive mistakes here are all in the same direction. A schedule that fires twice starts two
agent sessions and bills for both; a schedule that catches up after a month of being switched off
starts a month's worth at once. So most of this file is about the claim -- what the poller
advances, when it commits, and what a second poller sees.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from staffos.managed.errors import InvalidTriggerError, TriggerNotFoundError
from staffos.managed.models import ManagedTrigger
from staffos.managed.trigger_service import ManagedTriggerService, fire_due_triggers

OTHER_TENANT = str(uuid4())
EVENTS = [{"type": "user.message", "content": [{"type": "text", "text": "the nightly report"}]}]


@pytest.fixture
def tenant() -> str:
    """A workspace of this test's own -- committed rows outlive the test that wrote them."""
    return str(uuid4())


def _create(session: Session, tenant: str, **overrides) -> ManagedTrigger:
    kwargs = {
        "name": "nightly",
        "agent_id": str(uuid4()),
        "cron_expression": "0 3 * * *",
        "events": EVENTS,
    }
    kwargs.update(overrides)
    trigger = ManagedTriggerService.create(session=session, tenant_id=tenant, **kwargs)
    session.commit()
    return trigger


# ------------------------------------------------------------------- writing


def test_a_new_trigger_knows_when_it_next_fires(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant)
    assert trigger.next_run_at is not None
    assert trigger.next_run_at > naive_utc_now()


def test_a_schedule_that_cannot_be_read_is_refused_when_it_is_written(sqlite_session: Session, tenant: str) -> None:
    """A cron expression that only fails in the poller fails at 3am, in a log, to nobody."""
    with pytest.raises(InvalidTriggerError):
        _create(sqlite_session, tenant, cron_expression="not a cron expression")


def test_an_unknown_timezone_is_refused_too(sqlite_session: Session, tenant: str) -> None:
    with pytest.raises(InvalidTriggerError):
        _create(sqlite_session, tenant, timezone="Mars/Olympus_Mons")


def test_a_trigger_with_nothing_to_send_is_refused(sqlite_session: Session, tenant: str) -> None:
    """It would create a session, say nothing, and sit idle -- which is never what anyone meant."""
    with pytest.raises(InvalidTriggerError):
        _create(sqlite_session, tenant, events=[])


def test_creating_one_disabled_leaves_it_with_no_due_time(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant, enabled=False)
    assert trigger.next_run_at is None


def test_the_timezone_is_what_decides_when_three_am_is(sqlite_session: Session, tenant: str) -> None:
    """Two triggers with the same expression in different zones must not fire together."""
    tokyo = _create(sqlite_session, tenant, name="tokyo", timezone="Asia/Tokyo")
    london = _create(sqlite_session, tenant, name="london", timezone="Europe/London")
    assert tokyo.next_run_at != london.next_run_at


# ------------------------------------------------------------------ changing


def test_changing_the_schedule_recomputes_from_now(sqlite_session: Session, tenant: str) -> None:
    """Carrying the old due time forward would fire once more on a rule already replaced."""
    trigger = _create(sqlite_session, tenant, cron_expression="0 3 * * *")
    before = trigger.next_run_at

    updated = ManagedTriggerService.update(
        session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id, cron_expression="*/5 * * * *"
    )
    sqlite_session.commit()

    assert updated.next_run_at != before
    assert updated.next_run_at is not None
    assert updated.next_run_at - naive_utc_now() < timedelta(minutes=6)


def test_editing_something_else_leaves_the_schedule_alone(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant)
    before = trigger.next_run_at

    updated = ManagedTriggerService.update(
        session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id, name="renamed"
    )
    assert updated.next_run_at == before


def test_disabling_and_re_enabling_does_not_catch_up(sqlite_session: Session, tenant: str) -> None:
    """A month of missed occurrences firing at once is a bill, not a recovery."""
    trigger = _create(sqlite_session, tenant, cron_expression="*/5 * * * *")

    ManagedTriggerService.update(session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id, enabled=False)
    sqlite_session.commit()
    assert (
        ManagedTriggerService.get(session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id).next_run_at is None
    )

    back = ManagedTriggerService.update(session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id, enabled=True)
    sqlite_session.commit()
    assert back.next_run_at is not None
    assert back.next_run_at > naive_utc_now()


def test_a_trigger_belongs_to_one_tenant(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant)
    with pytest.raises(TriggerNotFoundError):
        ManagedTriggerService.get(session=sqlite_session, tenant_id=OTHER_TENANT, trigger_id=trigger.id)


def test_deleting_one_removes_it(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant)
    ManagedTriggerService.delete(session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id)
    sqlite_session.commit()

    with pytest.raises(TriggerNotFoundError):
        ManagedTriggerService.get(session=sqlite_session, tenant_id=tenant, trigger_id=trigger.id)


# -------------------------------------------------------------------- firing


def _due(session: Session, tenant: str, **overrides) -> ManagedTrigger:
    trigger = _create(session, tenant, **overrides)
    trigger.next_run_at = naive_utc_now() - timedelta(minutes=1)
    session.commit()
    return trigger


def test_claiming_advances_the_due_time_before_anything_else_happens(sqlite_session: Session, tenant: str) -> None:
    """The claim is the crash barrier: advance first, and a crash costs one run, not a loop."""
    trigger = _due(sqlite_session, tenant, cron_expression="*/5 * * * *")

    claimed = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)
    sqlite_session.commit()

    assert trigger.id in [row["id"] for row in claimed]
    sqlite_session.refresh(trigger)
    assert trigger.next_run_at is not None
    assert trigger.next_run_at > naive_utc_now()


def test_a_second_claim_finds_nothing_left(sqlite_session: Session, tenant: str) -> None:
    _due(sqlite_session, tenant, cron_expression="0 3 * * *")

    first = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)
    sqlite_session.commit()
    second = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)

    assert first
    assert [row["id"] for row in second] == []


def test_a_disabled_trigger_is_never_due(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant, enabled=False)
    claimed = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)
    assert trigger.id not in [row["id"] for row in claimed]


def test_a_trigger_not_yet_due_is_left_alone(sqlite_session: Session, tenant: str) -> None:
    trigger = _create(sqlite_session, tenant, cron_expression="0 3 * * *")
    before = trigger.next_run_at

    ManagedTriggerService.claim_due(session=sqlite_session, now=naive_utc_now(), limit=10)
    sqlite_session.commit()

    sqlite_session.refresh(trigger)
    assert trigger.next_run_at == before


def test_a_schedule_that_stopped_parsing_is_switched_off_not_retried_forever(
    sqlite_session: Session, tenant: str
) -> None:
    trigger = _due(sqlite_session, tenant)
    # Written straight to the column: the service would refuse this, which is the point -- the
    # only way to get here is data that predates a validation change or was edited by hand.
    trigger.cron_expression = "nonsense"
    sqlite_session.commit()

    claimed = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)
    sqlite_session.commit()

    assert [row["id"] for row in claimed] == []
    sqlite_session.refresh(trigger)
    assert trigger.next_run_at is None
    assert trigger.last_error


def test_firing_creates_a_session_and_writes_down_which_one(sqlite_session: Session, tenant: str) -> None:
    trigger = _due(sqlite_session, tenant)
    created: list[dict] = []

    def fake_create(**kwargs):
        created.append(kwargs)
        return {"id": "session-from-trigger"}

    report = fire_due_triggers(create=fake_create)

    assert report.fired == [trigger.id]
    assert created[0]["agent_id"] == trigger.agent_id
    assert created[0]["initial_events"] == EVENTS
    # The session carries the trigger that made it, so "which run was last Tuesday's" has an answer.
    assert created[0]["metadata"]["trigger_id"] == trigger.id

    sqlite_session.refresh(trigger)
    assert trigger.last_session_id == "session-from-trigger"
    assert trigger.last_error is None


def test_one_broken_trigger_does_not_stop_the_others(sqlite_session: Session, tenant: str) -> None:
    """Each firing gets its own transaction, so a deleted agent costs one run rather than the tick."""
    broken = _due(sqlite_session, tenant, name="broken")
    healthy = _due(sqlite_session, tenant, name="healthy")

    def fake_create(**kwargs):
        if kwargs["title"] == "broken":
            raise RuntimeError("agent is unavailable")
        return {"id": "ok"}

    report = fire_due_triggers(create=fake_create)

    assert healthy.id in report.fired
    assert broken.id in report.failed

    sqlite_session.refresh(broken)
    # Recorded rather than raised: the next occurrence is already scheduled, and somebody has to
    # be able to see why last night produced nothing.
    assert "agent is unavailable" in (broken.last_error or "")
    assert broken.next_run_at is not None


def test_a_failed_firing_still_advanced_the_schedule(sqlite_session: Session, tenant: str) -> None:
    trigger = _due(sqlite_session, tenant, cron_expression="*/5 * * * *")

    def always_fails(**_):
        raise RuntimeError("nope")

    fire_due_triggers(create=always_fails)

    sqlite_session.refresh(trigger)
    assert trigger.next_run_at is not None
    assert trigger.next_run_at > naive_utc_now()


def test_a_tick_with_nothing_due_does_nothing(sqlite_session: Session, tenant: str) -> None:
    _create(sqlite_session, tenant, cron_expression="0 3 * * *")

    def must_not_be_called(**_):
        raise AssertionError("nothing was due")

    report = fire_due_triggers(create=must_not_be_called)
    assert (report.fired, report.failed) == ([], [])


def test_the_batch_size_bounds_one_tick(sqlite_session: Session, tenant: str) -> None:
    """A thousand triggers coming due after an outage must not become one thousand-session tick."""
    for index in range(5):
        _due(sqlite_session, tenant, name=f"t{index}")

    claimed = ManagedTriggerService.claim_due(session=sqlite_session, limit=2)
    assert len(claimed) == 2


def test_claiming_copies_everything_the_firing_needs(sqlite_session: Session, tenant: str) -> None:
    """The rows' session is closed before any of them fires; an ORM object would be a trap."""
    _due(sqlite_session, tenant, budget={"type": "limit", "max_list_cost": {"amount": "100"}})

    claimed = ManagedTriggerService.claim_due(session=sqlite_session, limit=10)
    sqlite_session.commit()

    assert all(isinstance(row, dict) for row in claimed)
    assert claimed[0]["budget"] == {"type": "limit", "max_list_cost": {"amount": "100"}}


def test_the_due_time_is_computed_from_the_tick_not_from_the_row(sqlite_session: Session, tenant: str) -> None:
    """A trigger that was due for a week fires once and then resumes its normal rhythm."""
    trigger = _create(sqlite_session, tenant, cron_expression="*/5 * * * *")
    trigger.next_run_at = naive_utc_now() - timedelta(days=7)
    sqlite_session.commit()

    now = naive_utc_now()
    ManagedTriggerService.claim_due(session=sqlite_session, now=now, limit=10)
    sqlite_session.commit()

    sqlite_session.refresh(trigger)
    assert isinstance(trigger.next_run_at, datetime)
    # Forwards, and only just: the week of missed occurrences is skipped, not queued. Asserting
    # the lower bound matters as much as the upper one -- a schedule advanced *backwards* (which
    # is what a naive datetime handed to astimezone produces) also satisfies "less than six
    # minutes away" and leaves the trigger due forever.
    assert now < trigger.next_run_at < now + timedelta(minutes=6)
