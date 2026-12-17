"""Session spend: how it is counted, and when it stops the session.

The vocabulary is Claude Managed Agents': ``{"type": "limit", "max_list_cost": {"amount":
"2500", "currency": "USD"}}``, where ``amount`` is **integer cents as a string**. That looks
awkward until you try the alternatives -- a float loses cents at scale and an integer of
dollars cannot express them at all -- and it is the shape an integration written against that
product already sends.

**Money is Decimal here and nowhere near float.** Spend accumulates across turns, and a binary
float accumulating a hundred prices is off by an amount nobody can explain to a customer.
Accumulated spend is stored back as a decimal *string* for the same reason: JSON has one
numeric type and it is a float.

**The limit is checked between turns, not between model requests.** One turn can be many model
requests, and the backend reports usage only when the run ends, so that is the finest grain
available. Anthropic documents the same shape of caveat at its own granularity -- the request
that crosses the limit finishes first, so final spend can exceed the limit slightly. Here the
overshoot is bounded by one turn rather than one request, which is worth knowing before
setting a limit close to a single turn's cost.

**A currency mismatch stops the session rather than being ignored.** If a run reports a price
in a currency the budget was not written in, there is no honest conversion available, and the
two wrong answers -- enforce against the wrong number, or quietly stop enforcing -- are both
worse than saying so. See ``BudgetCurrencyMismatchError``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

#: How many of the run's usage fields carry money. Everything else in a usage document is a
#: count, and counts merge by addition without any of the care below.
_PRICE_FIELDS = ("prompt_price", "completion_price", "total_price")

#: Where accumulated spend lives on ``ManagedSession.usage``. A separate key from the run's own
#: ``total_price`` so that "what this run cost" and "what this session has cost" never get
#: confused for each other.
SPEND_KEY = "accumulated_cost"
CURRENCY_KEY = "currency"


class BudgetCurrencyMismatchError(Exception):
    """A run priced in a currency the budget cannot be compared against."""

    def __init__(self, *, budget_currency: str, usage_currency: str) -> None:
        super().__init__(
            f"the session budget is in {budget_currency} but this run was priced in "
            f"{usage_currency}; there is no conversion available"
        )
        self.budget_currency = budget_currency
        self.usage_currency = usage_currency


class CostLimit(BaseModel):
    """An amount of money, as integer minor units in a string."""

    model_config = ConfigDict(extra="forbid")

    amount: str
    currency: str = "USD"

    @field_validator("amount")
    @classmethod
    def _integral(cls, amount: str) -> str:
        """Refuse anything that is not a non-negative integer.

        A caller sending ``"25.00"`` means dollars and would get a limit a hundred times
        tighter than they intended. Better to refuse than to guess which unit they meant.
        """
        text = amount.strip()
        if not text.isdigit():
            raise ValueError("amount must be a non-negative integer number of minor units, as a string")
        return text

    @field_validator("currency")
    @classmethod
    def _normalised(cls, currency: str) -> str:
        return currency.strip().upper()

    @property
    def minor_units(self) -> Decimal:
        return Decimal(self.amount)


class SessionBudget(BaseModel):
    """The whole budget document."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["limit"] = "limit"
    max_list_cost: CostLimit


def parse_budget(raw: dict[str, Any] | None) -> SessionBudget | None:
    """Turn a stored or submitted budget document into a model. ``None`` means no limit."""
    if not raw:
        return None
    return SessionBudget.model_validate(raw)


def _decimal(value: Any) -> Decimal:
    """Read a price out of a usage document, whatever JSON turned it into.

    A ``Decimal`` survives a round trip as a string, an int or a float depending on who
    serialised it, so all three have to be readable -- and the float path goes through ``str``
    rather than ``Decimal(float)``, which would carry the float's binary error into the total.
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float | str):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return Decimal(0)
    return Decimal(0)


def accumulate(previous: dict[str, Any] | None, run_usage: dict[str, Any] | None) -> dict[str, Any]:
    """Fold one run's usage into the session's running total.

    Counts add. Prices add as decimals and are written back as strings. The run's own per-run
    fields are carried through as the latest values rather than summed, because "what the last
    run cost" is a useful thing to read and a meaningless thing to accumulate alongside a total
    that is already accumulating.
    """
    merged: dict[str, Any] = dict(previous or {})
    if not run_usage:
        return merged

    spend = _decimal(merged.get(SPEND_KEY)) + _decimal(run_usage.get("total_price"))

    for key, value in run_usage.items():
        if key in _PRICE_FIELDS or key == CURRENCY_KEY:
            merged[key] = value
        elif isinstance(value, int | float) and isinstance(merged.get(key), int | float):
            merged[key] = merged[key] + value
        else:
            merged[key] = value

    merged[SPEND_KEY] = str(spend)
    if run_usage.get(CURRENCY_KEY):
        merged[CURRENCY_KEY] = run_usage[CURRENCY_KEY]
    return merged


def spent_minor_units(usage: dict[str, Any] | None) -> Decimal:
    """What this session has cost so far, in the currency its runs were priced in."""
    if not usage:
        return Decimal(0)
    # Prices are in major units (dollars); the budget is in minor units (cents). Converting
    # here rather than at every comparison keeps one place that knows about the factor of 100.
    return _decimal(usage.get(SPEND_KEY)) * 100


def is_reached(budget: dict[str, Any] | None, usage: dict[str, Any] | None) -> bool:
    """Has this session spent its budget?

    ``>=`` rather than ``>``: a session that has spent exactly its limit has no budget left,
    and letting one more turn start would mean the limit is only ever enforced after it has
    already been exceeded.
    """
    parsed = parse_budget(budget)
    if parsed is None:
        return False

    usage_currency = (usage or {}).get(CURRENCY_KEY)
    if usage_currency and str(usage_currency).upper() != parsed.max_list_cost.currency:
        raise BudgetCurrencyMismatchError(
            budget_currency=parsed.max_list_cost.currency,
            usage_currency=str(usage_currency).upper(),
        )
    return spent_minor_units(usage) >= parsed.max_list_cost.minor_units


__all__ = [
    "CURRENCY_KEY",
    "SPEND_KEY",
    "BudgetCurrencyMismatchError",
    "CostLimit",
    "SessionBudget",
    "accumulate",
    "is_reached",
    "parse_budget",
    "spent_minor_units",
]
