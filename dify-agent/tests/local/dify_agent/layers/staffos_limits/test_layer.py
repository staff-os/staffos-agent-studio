"""[staffos] The run-limits layer: each limit stops a turn with its reason, and the loop guard
first hints and then stops."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, UserPromptPart

from dify_agent.layers.staffos_limits import StaffOSLimitsLayerConfig
from dify_agent.layers.staffos_limits.layer import Capability
from dify_agent.runtime.modules import REGISTRY

NAME = "staffos_limits"


def _ctx(config: dict[str, Any], **usage: int) -> Any:
    return SimpleNamespace(
        deps=SimpleNamespace(layers={NAME: {"config": config}}),
        usage=SimpleNamespace(**usage),
    )


def _request(messages: list[ModelMessage]) -> Any:
    return SimpleNamespace(messages=messages)


def _call(tool: str, **args: Any) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(tool_name=tool, args=args)])


def _check(capability: Capability, ctx: Any, messages: list[ModelMessage]) -> list[ModelMessage]:
    asyncio.run(capability.before_model_request(ctx, _request(messages)))
    return messages


def test_registered_with_the_runtime():
    assert REGISTRY[NAME] is not None


class TestConfig:
    def test_defaults_are_no_limits_and_the_guard(self):
        config = StaffOSLimitsLayerConfig()
        assert (config.max_steps, config.max_tool_calls, config.loop_warn_threshold, config.loop_stop_threshold) == (
            None,
            None,
            3,
            6,
        )

    def test_stop_must_come_after_warn(self):
        with pytest.raises(ValidationError):
            StaffOSLimitsLayerConfig(loop_warn_threshold=4, loop_stop_threshold=4)

    def test_unknown_fields_are_refused(self):
        with pytest.raises(ValidationError):
            StaffOSLimitsLayerConfig.model_validate({"max_cost": 1})


class TestLimits:
    def test_under_every_limit_passes(self):
        ctx = _ctx(
            {"max_steps": 5, "max_tool_calls": 5, "max_total_tokens": 1000}, requests=2, tool_calls=2, total_tokens=10
        )
        _check(Capability(NAME), ctx, [ModelRequest(parts=[UserPromptPart(content="hi")])])

    @pytest.mark.parametrize(
        ("config", "usage", "reason"),
        [
            ({"max_steps": 3}, {"requests": 3}, "[max_steps]"),
            ({"max_tool_calls": 2}, {"tool_calls": 3}, "[max_tool_calls]"),
            ({"max_total_tokens": 1000}, {"total_tokens": 1000}, "[max_total_tokens]"),
        ],
    )
    def test_each_limit_names_itself(self, config, usage, reason):
        with pytest.raises(UsageLimitExceeded) as raised:
            _check(Capability(NAME), _ctx(config, **usage), [])
        assert str(raised.value).startswith(reason)

    def test_steps_fall_back_to_this_turns_replies(self):
        capability = Capability(NAME)
        history: list[ModelMessage] = [_call("a"), _call("b")]
        # The first request of the turn records the history; it is not this turn's.
        _check(capability, _ctx({"max_steps": 2}), list(history))
        with pytest.raises(UsageLimitExceeded, match=r"^\[max_steps\]"):
            _check(capability, _ctx({"max_steps": 2}), [*history, _call("c", n=1), _call("d", n=2)])

    def test_the_duration_limit_is_a_timeout_around_the_turn(self):
        async def slow() -> Any:
            await asyncio.sleep(5)

        with pytest.raises(UsageLimitExceeded, match=r"^\[max_duration\]"):
            asyncio.run(Capability(NAME).wrap_run(_ctx({"max_duration_seconds": 1}), handler=cast(Any, slow)))

    def test_no_duration_limit_runs_the_turn_as_is(self):
        async def quick() -> str:
            return "done"

        assert asyncio.run(Capability(NAME).wrap_run(_ctx({}), handler=cast(Any, quick))) == "done"


class TestLoopGuard:
    CONFIG = {"loop_warn_threshold": 2, "loop_stop_threshold": 4}

    def test_hints_once_at_the_warn_threshold(self):
        capability = Capability(NAME)
        _check(capability, _ctx(self.CONFIG), [])
        messages: list[ModelMessage] = [
            _call("search", q="x"),
            _call("search", q="x"),
            ModelRequest(parts=[UserPromptPart(content="tool result")]),
        ]
        _check(capability, _ctx(self.CONFIG), messages)
        last = messages[-1]
        assert isinstance(last, ModelRequest)
        assert "`search`" in str(last.parts[-1].content)

        again: list[ModelMessage] = [*messages[:-1], _call("search", q="x"), ModelRequest(parts=[])]
        _check(capability, _ctx(self.CONFIG), again)
        assert again[-1].parts == []

    def test_different_arguments_are_different_calls(self):
        capability = Capability(NAME)
        _check(capability, _ctx(self.CONFIG), [])
        messages: list[ModelMessage] = [_call("search", q=str(n)) for n in range(5)]
        _check(capability, _ctx(self.CONFIG), messages)
        assert len(messages) == 5

    def test_argument_order_does_not_matter(self):
        capability = Capability(NAME)
        _check(capability, _ctx(self.CONFIG), [])
        messages: list[ModelMessage] = [
            ModelResponse(parts=[ToolCallPart(tool_name="t", args='{"a": 1, "b": 2}')]),
            ModelResponse(parts=[ToolCallPart(tool_name="t", args={"b": 2, "a": 1})]),
        ]
        _check(capability, _ctx(self.CONFIG), messages)
        assert isinstance(messages[-1], ModelRequest)

    def test_stops_at_the_stop_threshold(self):
        capability = Capability(NAME)
        _check(capability, _ctx(self.CONFIG), [])
        with pytest.raises(UsageLimitExceeded, match=r"^\[loop_detected\]"):
            _check(capability, _ctx(self.CONFIG), [_call("search", q="x") for _ in range(4)])

    def test_earlier_turns_do_not_count(self):
        capability = Capability(NAME)
        history: list[ModelMessage] = [_call("search", q="x") for _ in range(4)]
        _check(capability, _ctx(self.CONFIG), list(history))
        _check(capability, _ctx(self.CONFIG), [*history, _call("search", q="x")])
