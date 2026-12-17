"""Narrow the execution plane's event stream into the public Managed Agents vocabulary.

The Agent backend publishes `pydantic_ai_event`, a passthrough of whatever the underlying agent
library streams. It is rich, useful for debugging, and the wrong thing to publish: its shape is
owned by a third-party library, it changes between their releases, and it carries fields no
client should be branching on. This module is the boundary that stops it from reaching the
public history.

The rule this module follows, and the reason it looks conservative: **emit only what we can
name.** When a stream event does not yield the fields a public event promises, nothing is
emitted rather than a partial event or a passthrough blob. A client reading this history should
never have to know that pydantic-ai exists, and a history with a gap is recoverable in a way
that a history full of leaked internals is not.

Deltas are a second deliberate omission. `agent.message` is persisted once per turn with the
complete text, assembled here. Claude Managed Agents draws the same line -- its `event_delta`
family is streaming-only and never persisted -- because a history replayed from per-token rows
would be enormous and would force every reader to re-implement the reassembly.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from clients.agent_backend import (
    AgentBackendAgentMessageDeltaInternalEvent,
    AgentBackendInternalEvent,
    AgentBackendRunCancelledInternalEvent,
    AgentBackendRunFailedInternalEvent,
    AgentBackendRunStartedInternalEvent,
    AgentBackendRunSucceededInternalEvent,
    AgentBackendStreamInternalEvent,
)

from .events import ManagedEventType

logger = logging.getLogger(__name__)

#: Stream event kinds that announce a tool call. ``output_tool_call`` is the structured-output
#: tool, which is a real call the agent made and belongs in the history like any other.
_TOOL_CALL_KINDS = frozenset({"function_tool_call", "output_tool_call"})
_TOOL_RESULT_KINDS = frozenset({"function_tool_result", "output_tool_result"})

#: Part kinds that mean "the model is thinking". Built-in and plain variants both count.
_TOOL_CALL_PART_KINDS = frozenset({"tool-call", "builtin-tool-call"})
_TOOL_RETURN_PART_KINDS = frozenset({"tool-return", "builtin-tool-return"})

#: The ask-human tool. A deferred call to it is a question for the operator rather than an
#: ordinary external tool call, and gets its own public event so clients can render a prompt.
ASK_HUMAN_TOOL_NAME = "ask_human"


class TurnTranslator:
    """Translate one turn's worth of execution events into public events.

    Stateful by necessity: assistant text arrives as deltas and is published once at the end,
    and the thinking signal is deduplicated so a long reasoning stretch produces one marker
    rather than one per token.

    One instance per turn. Reusing an instance across turns would carry the previous turn's
    accumulated text into the next one.
    """

    def __init__(self) -> None:
        self._answer_parts: list[str] = []
        self._thinking_announced = False

    # ------------------------------------------------------------------ public

    @property
    def answer(self) -> str:
        """Assistant text accumulated so far, in arrival order."""
        return "".join(self._answer_parts)

    def translate(self, event: AgentBackendInternalEvent) -> list[tuple[ManagedEventType, dict[str, Any] | None]]:
        """Return the public events one execution event produces, in order.

        Terminal execution events (succeeded, failed, cancelled) are NOT translated here: they
        drive session state, which is the caller's decision to make, and turning them into
        events in two places would let the row and the history disagree. The caller handles
        them through the session service instead.
        """
        match event:
            case AgentBackendRunStartedInternalEvent():
                # session.status_running was already published when the turn was queued;
                # publishing it again on start would make a client think a second turn began.
                return []
            case AgentBackendAgentMessageDeltaInternalEvent():
                if event.delta:
                    self._answer_parts.append(event.delta)
                return []
            case AgentBackendStreamInternalEvent():
                return list(self._translate_stream(event))
            case (
                AgentBackendRunSucceededInternalEvent()
                | AgentBackendRunFailedInternalEvent()
                | AgentBackendRunCancelledInternalEvent()
            ):
                return []
        return []

    def final_message(self) -> tuple[ManagedEventType, dict[str, Any]] | None:
        """The single ``agent.message`` carrying this turn's assembled text, if any."""
        text = self.answer
        if not text:
            return None
        return ManagedEventType.AGENT_MESSAGE, {"content": [{"type": "text", "text": text}]}

    # ----------------------------------------------------------------- private

    def _translate_stream(
        self, event: AgentBackendStreamInternalEvent
    ) -> Iterator[tuple[ManagedEventType, dict[str, Any] | None]]:
        data = event.data
        if not isinstance(data, dict):
            return

        kind = data.get("event_kind")
        if kind in _TOOL_CALL_KINDS:
            part = data.get("part")
            if isinstance(part, dict):
                call = self._tool_call_payload(part)
                if call is not None:
                    yield ManagedEventType.AGENT_TOOL_USE, call
            return

        if kind in _TOOL_RESULT_KINDS:
            payload = self._tool_result_payload(data)
            if payload is not None:
                yield ManagedEventType.AGENT_TOOL_RESULT, payload
            return

        if kind == "part_start":
            part = data.get("part")
            if isinstance(part, dict):
                yield from self._translate_part(part)
            return

        if kind == "part_delta":
            delta = data.get("delta")
            if isinstance(delta, dict) and delta.get("part_delta_kind") == "thinking":
                yield from self._announce_thinking()
            return

    def _translate_part(self, part: dict[str, Any]) -> Iterator[tuple[ManagedEventType, dict[str, Any] | None]]:
        part_kind = part.get("part_kind")
        if part_kind == "thinking":
            yield from self._announce_thinking()
            return
        if part_kind in _TOOL_CALL_PART_KINDS:
            call = self._tool_call_payload(part)
            if call is not None:
                yield ManagedEventType.AGENT_TOOL_USE, call
            return
        if part_kind in _TOOL_RETURN_PART_KINDS:
            result = self._tool_call_payload(part, content_key="content")
            if result is not None:
                yield ManagedEventType.AGENT_TOOL_RESULT, result

    def _announce_thinking(self) -> Iterator[tuple[ManagedEventType, dict[str, Any] | None]]:
        """Emit the thinking marker at most once per turn.

        The marker carries no content, matching Claude Managed Agents: extended thinking is a
        progress signal to render, not transcript the client is entitled to.
        """
        if self._thinking_announced:
            return
        self._thinking_announced = True
        yield ManagedEventType.AGENT_THINKING, None

    @staticmethod
    def _tool_call_payload(part: dict[str, Any], *, content_key: str | None = None) -> dict[str, Any] | None:
        """Extract the public fields of a tool call or return, or None if they are not there.

        A tool event without a name is not useful to any client and is more likely to be a
        stream shape we do not understand than a real call, so it is dropped rather than
        published with holes in it.
        """
        tool_name = part.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name:
            return None
        payload: dict[str, Any] = {"tool_name": tool_name}
        call_id = part.get("tool_call_id")
        if isinstance(call_id, str) and call_id:
            payload["tool_call_id"] = call_id
        if content_key is None:
            args = part.get("args")
            if args is not None:
                payload["args"] = args
        else:
            content = part.get(content_key)
            if content is not None:
                payload["content"] = content
        return payload

    @staticmethod
    def _tool_result_payload(data: dict[str, Any]) -> dict[str, Any] | None:
        part = data.get("part") or data.get("result")
        if isinstance(part, dict):
            return TurnTranslator._tool_call_payload(part, content_key="content")

        tool_name = data.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name:
            return None
        payload: dict[str, Any] = {"tool_name": tool_name}
        call_id = data.get("tool_call_id")
        if isinstance(call_id, str) and call_id:
            payload["tool_call_id"] = call_id
        content = data.get("content")
        if content is not None:
            payload["content"] = content
        return payload


__all__ = ["ASK_HUMAN_TOOL_NAME", "TurnTranslator"]
