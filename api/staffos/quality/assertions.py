"""Deterministic process assertions over one Agent evaluation attempt.

Upstream's Agent metrics are all model-judged (task completion, trajectory quality, tool
selection...). They answer "was this good", and answer it a little differently each time. Some
questions have a plain yes or no and should never cost a judge call or vary between runs: did the
Agent call the tool it must call, did it stay away from the one it must not, did it stay within a
number of tool calls. These read the tool calls upstream already records for every Agent attempt
(``AgentEvaluationItem.tool_calls`` in ``evaluation_run_items.target_result_json``).

Three kinds, kept to what that record can actually prove:

* ``must_call``      -- ``tool`` was called at least once;
* ``must_not_call``  -- ``tool`` was never called;
* ``max_tool_calls`` -- at most ``value`` tool calls in the attempt.

A tool matches by its name or by its stable reference (``tool_ref``), compared exactly.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter


class MustCall(BaseModel):
    type: Literal["must_call"]
    tool: str = Field(min_length=1, max_length=255)


class MustNotCall(BaseModel):
    type: Literal["must_not_call"]
    tool: str = Field(min_length=1, max_length=255)


class MaxToolCalls(BaseModel):
    type: Literal["max_tool_calls"]
    value: int = Field(ge=0, le=10_000)


Assertion = Annotated[MustCall | MustNotCall | MaxToolCalls, Field(discriminator="type")]
_assertions = TypeAdapter(list[Assertion])
MAX_ASSERTIONS = 20


def parse(raw: Any) -> list[MustCall | MustNotCall | MaxToolCalls]:
    """Validate a list of assertions; raises ``pydantic.ValidationError`` on anything else."""
    parsed = _assertions.validate_python(raw or [])
    if len(parsed) > MAX_ASSERTIONS:
        raise ValueError(f"At most {MAX_ASSERTIONS} assertions.")
    return parsed


def _called(tool_calls: Sequence[Mapping[str, Any]], tool: str) -> bool:
    return any(call.get("name") == tool or call.get("tool_ref") == tool for call in tool_calls)


def check(
    assertions: Sequence[MustCall | MustNotCall | MaxToolCalls],
    tool_calls: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Return one ``{"type", "target", "passed", "detail"}`` per assertion.

    ``tool_calls`` is None when the attempt left no record (it failed before the Agent ran, or the
    target was not an Agent); every assertion then fails, since none of them can be shown to hold.
    """
    results = [_check_one(assertion, tool_calls) for assertion in assertions]
    return results


def _check_one(assertion: Any, tool_calls: Sequence[Mapping[str, Any]] | None) -> dict[str, Any]:
    """One assertion against one attempt's tool calls; with no tool record it cannot hold."""
    if tool_calls is None:
        return {"type": assertion.type, "target": _target(assertion), "passed": False, "detail": "no_tool_record"}
    if isinstance(assertion, MustCall):
        passed = _called(tool_calls, assertion.tool)
        detail = None if passed else "not_called"
    elif isinstance(assertion, MustNotCall):
        passed = not _called(tool_calls, assertion.tool)
        detail = None if passed else "called"
    else:
        passed = len(tool_calls) <= assertion.value
        detail = None if passed else f"{len(tool_calls)} calls"
    return {"type": assertion.type, "target": _target(assertion), "passed": passed, "detail": detail}


def _target(assertion: MustCall | MustNotCall | MaxToolCalls) -> str:
    return str(assertion.value) if isinstance(assertion, MaxToolCalls) else assertion.tool
