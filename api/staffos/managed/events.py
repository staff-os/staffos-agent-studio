"""Public event vocabulary of the Managed Agents surface.

The names follow the ``{domain}.{action}`` convention Claude Managed Agents and Qoder Cloud
Agents both use, and carry the same meanings, so an integration written against either reads
this stream without a translation table. Two names are ours and have no counterpart there:
``agent.ask_human`` and ``agent.binding_file_ready``, both of which describe capabilities this
platform has and those products do not.

**This vocabulary is a contract, not an internal enum.** The execution plane emits its own
richer event shapes -- in particular ``pydantic_ai_event``, which is a passthrough of whatever
the underlying agent library streams. That one is deliberately *not* published here: it would
tie the public surface to a third-party library's release cycle, and it carries fields no
client should be reading. `translation.py` narrows it into the names below.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ManagedEventType(StrEnum):
    """Every event type that can appear in a session's persisted history."""

    # --- user domain: what the caller put into the session -------------------
    USER_MESSAGE = "user.message"
    USER_INTERRUPT = "user.interrupt"
    USER_TOOL_CONFIRMATION = "user.tool_confirmation"
    USER_TOOL_RESULT = "user.tool_result"

    # --- agent domain: what the agent produced ------------------------------
    AGENT_MESSAGE = "agent.message"
    AGENT_THINKING = "agent.thinking"
    AGENT_TOOL_USE = "agent.tool_use"
    AGENT_TOOL_RESULT = "agent.tool_result"
    AGENT_MCP_TOOL_USE = "agent.mcp_tool_use"
    AGENT_MCP_TOOL_RESULT = "agent.mcp_tool_result"
    AGENT_THREAD_CONTEXT_COMPACTED = "agent.thread_context_compacted"
    # Ours: the agent is blocked on a human answer. The matching reply arrives as
    # USER_TOOL_RESULT carrying the same tool_call_id.
    AGENT_ASK_HUMAN = "agent.ask_human"
    # Ours: a file the agent produced is retrievable through the session's file endpoints.
    AGENT_BINDING_FILE_READY = "agent.binding_file_ready"

    # --- session domain: state the control plane owns -----------------------
    SESSION_STATUS_RUNNING = "session.status_running"
    SESSION_STATUS_IDLE = "session.status_idle"
    SESSION_STATUS_RESCHEDULING = "session.status_rescheduling"
    SESSION_STATUS_TERMINATED = "session.status_terminated"
    SESSION_ERROR = "session.error"
    SESSION_USAGE = "session.usage"
    SESSION_UPDATED = "session.updated"
    SESSION_DELETED = "session.deleted"

    # --- span domain: observability markers ---------------------------------
    SPAN_MODEL_REQUEST_START = "span.model_request_start"
    SPAN_MODEL_REQUEST_END = "span.model_request_end"


#: Event types a client is allowed to POST. Everything else is emitted by the platform, and
#: accepting it from outside would let a caller forge history -- an ``agent.message`` that the
#: agent never produced is indistinguishable from a real one once it is in the table.
CLIENT_SENDABLE_EVENT_TYPES = frozenset(
    {
        ManagedEventType.USER_MESSAGE,
        ManagedEventType.USER_INTERRUPT,
        ManagedEventType.USER_TOOL_CONFIRMATION,
        ManagedEventType.USER_TOOL_RESULT,
    }
)

#: Of those, the ones that start work. The rest either stop work (``user.interrupt``) or answer
#: a question the agent is already blocked on, which resumes the turn that asked it.
TURN_STARTING_EVENT_TYPES = frozenset({ManagedEventType.USER_MESSAGE})

#: Event types that terminate a stream: a client consuming SSE can stop after seeing one.
STREAM_TERMINAL_EVENT_TYPES = frozenset(
    {
        ManagedEventType.SESSION_STATUS_IDLE,
        ManagedEventType.SESSION_STATUS_TERMINATED,
        ManagedEventType.SESSION_DELETED,
    }
)


def text_message(text: str) -> dict[str, Any]:
    """Build the content payload of a plain text message event.

    Content is always a list of blocks even when there is exactly one, matching both reference
    products. A client that special-cases the single-block shape breaks the first time an image
    or a document arrives alongside the text.
    """
    return {"content": [{"type": "text", "text": text}]}


def status_idle(stop_reason: str) -> dict[str, Any]:
    return {"stop_reason": stop_reason}


def session_error(reason: str, message: str, *, retryable: bool) -> dict[str, Any]:
    """Build a ``session.error`` payload.

    ``retryable`` is what tells a client whether to wait for a ``session.status_rescheduling``
    or to give up, so it is always present rather than inferred from the reason string.
    """
    return {"error": {"reason": reason, "message": message, "retryable": retryable}}


def session_usage(usage: dict[str, Any], budget: dict[str, Any] | None) -> dict[str, Any]:
    """Build a ``session.usage`` payload.

    ``budget`` echoes the session's budget, or null when it has none -- the same shape Claude
    Managed Agents uses, so a client can render remaining spend without a second request.
    """
    return {"usage": usage, "budget": budget}


__all__ = [
    "CLIENT_SENDABLE_EVENT_TYPES",
    "STREAM_TERMINAL_EVENT_TYPES",
    "TURN_STARTING_EVENT_TYPES",
    "ManagedEventType",
    "session_error",
    "session_usage",
    "status_idle",
    "text_message",
]
