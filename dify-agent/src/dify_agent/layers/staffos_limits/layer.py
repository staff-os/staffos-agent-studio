"""[staffos] Per-Agent run limits and the repeated-tool-call guard.

The runtime stops every turn at ``_MAX_AGENT_STEPS_PER_RUN`` (500) model requests and nothing
else. This layer holds a turn to what the API sends for its Agent -- model requests, tool calls,
total tokens, seconds -- and watches for the commonest way an Agent wastes a turn: calling the
same tool with the same arguments again and again.

Everything is checked before each model request, from the run's own usage counters, so nothing
here needs the runner to change; the runner's own limit stays as the ceiling above it. A limit is
enforced by raising ``UsageLimitExceeded``, which the runner already reports as
``agent_run_limit_exceeded``; the message starts with the reason in brackets
(``[max_steps]``, ``[max_tool_calls]``, ``[max_total_tokens]``, ``[max_duration]``,
``[loop_detected]``) so logs and traces say which limit it was.

What the check can and cannot promise: it runs between model requests, so the tool calls of the
model reply that crossed a limit have already run, and a request in flight is not interrupted by
the token limit. ``max_duration`` is the exception: it is a timeout around the whole turn.

The loop guard counts (tool name, arguments) pairs among this turn's tool calls. At
``loop_warn_threshold`` repeats the model is told, once per pair, in the same request that carries
the last result -- most models change course when told. At ``loop_stop_threshold`` the turn stops.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import replace
from typing import Any, override

from pydantic import BaseModel, ConfigDict
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.capabilities.abstract import WrapRunHandler
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.run import AgentRunResult

from dify_agent.layers.staffos_limits.configs import StaffOSLimitsLayerConfig
from dify_agent.runtime.context import Deps

LOOP_HINT = (
    "Note from the runtime: you have called `{tool}` {count} times in this turn with exactly the same "
    "arguments, and repeating it will not give a different result. Use what you already have, try a "
    "different approach, or explain to the user what is blocking you. The turn will be stopped if the "
    "same call keeps repeating."
)


class Config(StaffOSLimitsLayerConfig):
    pass


class State(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _fingerprint(part: ToolCallPart) -> tuple[str, str]:
    try:
        arguments: Any = part.args_as_dict()
    except Exception:
        arguments = part.args
    try:
        canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        canonical = repr(arguments)
    return part.tool_name, canonical


def _usage_count(ctx: RunContext[Deps], name: str) -> int | None:
    value = getattr(getattr(ctx, "usage", None), name, None)
    return value if isinstance(value, int) else None


class Capability(AbstractCapability[Deps]):
    def __init__(self, name: str):
        self.id = name
        self.name = name
        # Model replies already in the history when this turn began, so the guard counts only this turn's.
        self._history_responses: int | None = None
        self._warned: set[tuple[str, str]] = set()

    def _config(self, ctx: RunContext[Deps]) -> Config:
        return Config.model_validate(ctx.deps.layers[self.name]["config"])

    @override
    async def wrap_run(self, ctx: RunContext[Deps], *, handler: WrapRunHandler) -> AgentRunResult:
        seconds = self._config(ctx).max_duration_seconds
        if seconds is None:
            return await handler()
        timeout = asyncio.timeout(seconds)
        try:
            async with timeout:
                return await handler()
        except TimeoutError as exc:
            if not timeout.expired():
                raise
            raise UsageLimitExceeded(f"[max_duration] The turn reached its limit of {seconds} seconds") from exc

    def _turn_responses(self, messages: list[ModelMessage]) -> list[ModelResponse]:
        responses = [message for message in messages if isinstance(message, ModelResponse)]
        if self._history_responses is None:
            self._history_responses = len(responses)
        return responses[self._history_responses :]

    @override
    async def before_model_request(
        self, ctx: RunContext[Deps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        config = self._config(ctx)
        responses = self._turn_responses(request_context.messages)
        calls = [part for response in responses for part in response.parts if isinstance(part, ToolCallPart)]

        requests = _usage_count(ctx, "requests")
        if requests is None:
            requests = len(responses)
        if config.max_steps is not None and requests >= config.max_steps:
            raise UsageLimitExceeded(f"[max_steps] The turn reached its limit of {config.max_steps} model requests")

        tool_calls = _usage_count(ctx, "tool_calls")
        if tool_calls is None:
            tool_calls = len(calls)
        if config.max_tool_calls is not None and tool_calls > config.max_tool_calls:
            raise UsageLimitExceeded(
                f"[max_tool_calls] The turn went over its limit of {config.max_tool_calls} tool calls"
            )

        total_tokens = _usage_count(ctx, "total_tokens")
        if config.max_total_tokens is not None and total_tokens is not None and total_tokens >= config.max_total_tokens:
            raise UsageLimitExceeded(
                f"[max_total_tokens] The turn reached its limit of {config.max_total_tokens} tokens"
            )

        counts = Counter(_fingerprint(call) for call in calls)
        hints: list[str] = []
        for fingerprint, count in counts.most_common():
            if count >= config.loop_stop_threshold:
                raise UsageLimitExceeded(
                    f"[loop_detected] `{fingerprint[0]}` was called {count} times in this turn with the same arguments"
                )
            if count >= config.loop_warn_threshold and fingerprint not in self._warned:
                self._warned.add(fingerprint)
                hints.append(LOOP_HINT.format(tool=fingerprint[0], count=count))
        if hints:
            _append_hint(request_context.messages, "\n\n".join(hints))
        return request_context


def _append_hint(messages: list[ModelMessage], hint: str) -> None:
    """Add the hint to the request carrying the latest tool results, or as a request of its own."""
    if messages and isinstance(messages[-1], ModelRequest):
        last = messages[-1]
        messages[-1] = replace(last, parts=[*last.parts, UserPromptPart(content=hint)])
    else:
        messages.append(ModelRequest(parts=[UserPromptPart(content=hint)]))
