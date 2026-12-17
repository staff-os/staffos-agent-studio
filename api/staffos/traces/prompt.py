"""A model request as the model received it: the system prompt back in front of its messages.

Upstream's normalisation (``services.tracing.normalization``) makes a model request's inputs out of
``gen_ai.input.messages`` and leaves ``gen_ai.system_instructions`` out -- the prompt the agent
backend assembles from its layers (the shell tools, skills, the Agent's own prompt). Read without
it, a request looks as if the model was given the user's words alone, and the first question of
most investigations -- *what was the model told?* -- has no answer.

Two pieces, one at each end of collection:

``instruction_parts`` -- at ingest (``collection.keep_system_prompt_whole``)
    Upstream cuts every captured string at 16,000 characters. The system prompt is a single
    string, the built-in shell instructions alone are about 10,000, and the Agent's own prompt
    comes after them -- so it is the Agent's own words that a cut would lose. A run collected for
    the local store only keeps the instructions whole, normalised to the one shape read back here.

``as_sent`` -- when the tree is written (``store.keep``)
    The agent backend's model adapter (``dify-agent``, ``adapters/llm/model.py``) decides the
    messages the model gets, and a model request's inputs are rebuilt by its rules, so the viewer
    shows one list that matches what the model received rather than pieces to put together:

    * ``_order_system_messages_first`` -- a single leading system message: the text of every
      system message in the history, then every instruction part, joined by a blank line.
    * ``_map_tool_return_part_to_prompt_message`` -- each tool result is a message of its own with
      role ``tool``. OpenTelemetry files tool results under the ``user`` request they came back
      in; they are taken out of it, in place, and the request's other parts stay one message.

    When the adapter changes these rules, change them here too.

    Only the agent backend's requests are in that shape -- OpenTelemetry's ``{role, parts}``. A
    workflow's model node is traced from what upstream saved for it, ``[{role, text, files}]``,
    which already is what that node sent, system prompt included; it is left as it is.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

SYSTEM_INSTRUCTIONS = "gen_ai.system_instructions"

type Part = dict[str, str]


def instruction_parts(value: object) -> list[Part]:
    """The instruction parts a span reported, as ``[{"type", "content"}]``; anything else is dropped.

    The attribute arrives as the JSON text an OpenTelemetry attribute has to be, or already
    decoded once upstream has stored it.
    """
    if isinstance(value, str):
        if not value.lstrip().startswith(("[", "{")):
            return [{"type": "text", "content": value}]
        try:
            value = json.loads(value)
        except ValueError:
            return [{"type": "text", "content": value}]
    if isinstance(value, Mapping):
        value = [value]
    if not isinstance(value, list):
        return []
    parts: list[Part] = []
    for part in value:
        if isinstance(part, str):
            parts.append({"type": "text", "content": part})
        elif isinstance(part, Mapping) and isinstance(part.get("content"), str):
            parts.append({"type": str(part.get("type") or "text"), "content": part["content"]})
    return parts


def _texts(message: Mapping[str, Any]) -> list[str]:
    parts = message.get("parts")
    if not isinstance(parts, list):
        return []
    return [
        part["content"]
        for part in parts
        if isinstance(part, Mapping) and part.get("type") == "text" and isinstance(part.get("content"), str)
    ]


def _is_tool_result(part: object) -> bool:
    return isinstance(part, Mapping) and part.get("type") == "tool_call_response"


def _with_tool_messages(message: Mapping[str, Any]) -> list[Any]:
    """A ``user`` request split around its tool results, each of which becomes a ``tool`` message."""
    parts = message.get("parts")
    if message.get("role") != "user" or not isinstance(parts, list) or not any(map(_is_tool_result, parts)):
        return [message]
    split: list[Any] = []
    pending: list[Any] = []
    for part in parts:
        if not _is_tool_result(part):
            pending.append(part)
            continue
        if pending:
            split.append({**message, "parts": pending})
            pending = []
        split.append({"role": "tool", "parts": [part]})
    if pending:
        split.append({**message, "parts": pending})
    return split


def as_sent(inputs: Any, instructions: list[Part]) -> Any:
    """``inputs`` as the adapter sends them: one leading system message, tool results on their own.

    Returned unchanged when neither rule has anything to do -- no system content, no tool result --
    and when a message is not in the agent backend's shape (see the module docstring).
    """
    if isinstance(inputs, list):
        messages: list[Any] = inputs
    else:
        messages = [] if inputs is None else [inputs]
    if any(isinstance(message, Mapping) and not isinstance(message.get("parts"), list) for message in messages):
        return inputs
    system: list[str] = []
    rest: list[Any] = []
    for message in messages:
        if isinstance(message, Mapping) and message.get("role") == "system":
            system.extend(_texts(message))
        elif isinstance(message, Mapping):
            rest.extend(_with_tool_messages(message))
        else:
            rest.append(message)
    system.extend(part["content"] for part in instructions if part["type"] == "text")
    contents = [text for text in system if text.strip()]
    if not contents:
        return rest if rest != messages else inputs
    return [{"role": "system", "parts": [{"type": "text", "content": "\n\n".join(contents)}]}, *rest]
