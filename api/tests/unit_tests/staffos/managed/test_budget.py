"""Session spend: how it adds up, and what stops when it runs out.

Money is the one thing in this surface where being approximately right is being wrong, so most
of this file is about the arithmetic rather than the plumbing: a hundred turns of decimal
prices have to add to the number a customer would get with a calculator, and the unit the
budget is written in has to be the unit it is compared in.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.agent import Agent, AgentConfigSnapshot, AgentKind, AgentScope, AgentSource, AgentStatus
from models.agent_config_entities import AgentSoulConfig
from staffos.managed.api_service import ManagedAgentsApi
from staffos.managed.budget import BudgetCurrencyMismatchError, accumulate, is_reached, spent_minor_units
from staffos.managed.errors import InvalidBudgetError, SessionBudgetReachedError
from staffos.managed.models import ManagedSession, ManagedSessionStopReason

TENANT = str(uuid4())

#: 25 dollars, as the integer cents Claude Managed Agents' vocabulary uses.
LIMIT = {"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}}


# ---------------------------------------------------------------- arithmetic


def test_spend_adds_as_a_decimal_not_a_float() -> None:
    """A hundred turns at a price a float cannot hold is where this goes wrong silently."""
    usage: dict = {}
    for _ in range(100):
        usage = accumulate(usage, {"total_price": "0.07", "currency": "USD"})

    # 0.07 * 100 in binary floating point is 7.000000000000001.
    assert Decimal(usage["accumulated_cost"]) == Decimal("7.00")
    assert spent_minor_units(usage) == Decimal(700)


def test_counts_add_but_the_runs_own_prices_are_replaced() -> None:
    """Accumulating per-run prices alongside a running total would double-count them."""
    first = accumulate(None, {"total_tokens": 100, "total_price": "1.00", "currency": "USD"})
    second = accumulate(first, {"total_tokens": 50, "total_price": "0.50", "currency": "USD"})

    assert second["total_tokens"] == 150
    assert second["total_price"] == "0.50"
    assert Decimal(second["accumulated_cost"]) == Decimal("1.50")


def test_a_price_survives_however_json_serialised_it() -> None:
    """A Decimal comes back as a string, an int or a float depending on who dumped it."""
    for value in ("1.25", 1.25, Decimal("1.25")):
        assert Decimal(accumulate(None, {"total_price": value})["accumulated_cost"]) == Decimal("1.25")

    # An int price is whole units, not minor units -- 1 means one dollar.
    assert spent_minor_units(accumulate(None, {"total_price": 1})) == Decimal(100)


def test_a_run_with_no_usage_changes_nothing() -> None:
    before = accumulate(None, {"total_price": "1.00"})
    assert accumulate(before, None) == before


# -------------------------------------------------------------- the decision


def test_a_session_without_a_budget_is_never_reached() -> None:
    assert is_reached(None, {"accumulated_cost": "999999"}) is False


def test_the_limit_is_compared_in_the_unit_it_was_written_in() -> None:
    """The budget is cents and the prices are dollars; mixing them is off by a hundred."""
    assert is_reached(LIMIT, {"accumulated_cost": "24.99", "currency": "USD"}) is False
    assert is_reached(LIMIT, {"accumulated_cost": "25.01", "currency": "USD"}) is True


def test_spending_exactly_the_limit_counts_as_reached() -> None:
    """Otherwise the limit is only ever enforced after it has already been exceeded."""
    assert is_reached(LIMIT, {"accumulated_cost": "25.00", "currency": "USD"}) is True


def test_an_amount_that_is_not_integer_minor_units_is_refused() -> None:
    """ "25.00" means dollars to whoever wrote it and would be a limit 100x tighter."""
    with pytest.raises(ValueError):
        is_reached({"type": "limit", "max_list_cost": {"amount": "25.00"}}, {})


def test_a_currency_the_budget_cannot_be_compared_against_is_reported() -> None:
    """There is no honest conversion, and both ways of guessing are worse than saying so."""
    with pytest.raises(BudgetCurrencyMismatchError):
        is_reached(LIMIT, {"accumulated_cost": "1.00", "currency": "EUR"})


# -------------------------------------------------------------- the session


def _agent(session: Session) -> str:
    from datetime import UTC, datetime

    now = datetime.now(UTC).replace(tzinfo=None)
    agent_id = str(uuid4())
    snapshot_id = str(uuid4())
    session.execute(
        sa.insert(AgentConfigSnapshot).values(
            id=snapshot_id,
            tenant_id=TENANT,
            agent_id=agent_id,
            version=1,
            config_snapshot=AgentSoulConfig(),
            created_at=now,
            updated_at=now,
        )
    )
    session.execute(
        sa.insert(Agent).values(
            id=agent_id,
            tenant_id=TENANT,
            name=f"budget-agent-{agent_id[:8]}",
            description="",
            role="",
            agent_kind=AgentKind.DIFY_AGENT,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
            active_config_snapshot_id=snapshot_id,
            active_config_has_model=True,
            active_config_is_published=True,
            status=AgentStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    return agent_id


@pytest.fixture
def no_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("staffos.managed.api_service.dispatch_turn", lambda **_: None)


@pytest.mark.usefixtures("no_dispatch")
def test_a_malformed_budget_is_refused_at_creation(sqlite_session: Session) -> None:
    """A 400 on the request that made the mistake, not a crash on the first turn's check."""
    agent_id = _agent(sqlite_session)

    with pytest.raises(InvalidBudgetError):
        ManagedAgentsApi.create_session(
            tenant_id=TENANT, agent_id=agent_id, budget={"type": "limit", "max_list_cost": {"amount": "lots"}}
        )


@pytest.mark.usefixtures("no_dispatch")
def test_a_session_that_has_spent_its_budget_refuses_new_work(sqlite_session: Session) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, budget=LIMIT)

    sqlite_session.execute(
        sa.update(ManagedSession)
        .where(ManagedSession.id == created["id"])
        .values(usage={"accumulated_cost": "30.00", "currency": "USD"})
    )
    sqlite_session.commit()

    with pytest.raises(SessionBudgetReachedError):
        ManagedAgentsApi.send_events(
            tenant_id=TENANT,
            session_id=created["id"],
            events=[{"type": "user.message", "content": [{"type": "text", "text": "more"}]}],
        )

    # Refused before anything was appended, so the history is untouched.
    assert ManagedAgentsApi.list_events(tenant_id=TENANT, session_id=created["id"])["data"] == []


@pytest.mark.usefixtures("no_dispatch")
def test_raising_the_budget_makes_the_session_usable_again(sqlite_session: Session) -> None:
    """The session is not terminated, just out of money -- which the caller can fix."""
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, budget=LIMIT)
    sqlite_session.execute(
        sa.update(ManagedSession)
        .where(ManagedSession.id == created["id"])
        .values(usage={"accumulated_cost": "30.00", "currency": "USD"})
    )
    sqlite_session.commit()

    ManagedAgentsApi.update_session(tenant_id=TENANT, session_id=created["id"], clear_budget=True)

    sent = ManagedAgentsApi.send_events(
        tenant_id=TENANT,
        session_id=created["id"],
        events=[{"type": "user.message", "content": [{"type": "text", "text": "more"}]}],
    )
    assert sent["events"]


@pytest.mark.usefixtures("no_dispatch")
def test_a_budget_still_under_the_limit_lets_work_through(sqlite_session: Session) -> None:
    agent_id = _agent(sqlite_session)
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, budget=LIMIT)
    sqlite_session.execute(
        sa.update(ManagedSession)
        .where(ManagedSession.id == created["id"])
        .values(usage={"accumulated_cost": "1.00", "currency": "USD"})
    )
    sqlite_session.commit()

    sent = ManagedAgentsApi.send_events(
        tenant_id=TENANT,
        session_id=created["id"],
        events=[{"type": "user.message", "content": [{"type": "text", "text": "more"}]}],
    )
    assert sent["events"]


def test_the_stop_reason_names_the_budget_when_a_turn_exhausts_it() -> None:
    """A client reading status_idle has to be able to tell this from a finished turn."""
    from staffos.managed.turn_runner import _budget_reached

    managed = ManagedSession(
        id=str(uuid4()),
        tenant_id=TENANT,
        agent_id=str(uuid4()),
        agent_config_version_id=str(uuid4()),
        agent_config_version_kind="snapshot",
        budget=LIMIT,
        usage=accumulate(None, {"total_price": "26.00", "currency": "USD"}),
        event_seq=0,
    )

    assert _budget_reached(managed) is True
    assert ManagedSessionStopReason.BUDGET_REACHED.value == "budget_reached"
