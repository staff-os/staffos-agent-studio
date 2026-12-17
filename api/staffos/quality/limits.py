"""Per-Agent run limits, the deployment's caps, and the layer that carries them to the agent backend.

Upstream stops an Agent turn at 500 model requests and nothing else; the number is written into
the runtime. Here an Agent can be given limits of its own -- model requests, tool calls, total
tokens, wall-clock seconds -- and the deployment caps what any Agent may be given
(``STAFFOS_AGENT_*_CAP``). The effective limit is the smaller of the two; an Agent can be held
tighter than the deployment, never looser.

Limits are kept per Agent, not per configuration version: they are an operator's decision about
how far a run may go, and they take effect on the next turn without republishing.

They reach the runtime as one more layer in every Agent run request -- ``staffos_limits``, known
to the enterprise agent backend (``dify_agent.layers.staffos_limits``) -- appended by the
``agent_backend.run_layers`` filter at the end of upstream's request builder. The same layer
carries the repeated-tool-call guard's thresholds, so the guard runs for every Agent, limits or
not. Agent App turns, workflow Agent nodes, previews, Managed Agents turns and evaluation attempts
all go through that builder, so all of them are held to the same limits.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import get_session_maker
from staffos import hooks
from staffos.quality.models import AgentRunLimits

logger = logging.getLogger(__name__)

LAYER_NAME = "staffos_limits"
#: The runtime's own ceiling (``dify_agent.runtime.runner._MAX_AGENT_STEPS_PER_RUN``).
RUNTIME_MAX_STEPS = 500


class LimitsPayload(BaseModel):
    max_steps: int | None = Field(default=None, ge=1, le=RUNTIME_MAX_STEPS)
    max_tool_calls: int | None = Field(default=None, ge=1, le=100_000)
    max_total_tokens: int | None = Field(default=None, ge=1_000, le=100_000_000)
    max_duration_seconds: int | None = Field(default=None, ge=10, le=24 * 3600)


def _capped(value: int | None, cap: int) -> int | None:
    """The smaller of an Agent's own limit and a deployment cap; a cap of 0 is no cap."""
    if cap <= 0:
        return value
    return cap if value is None else min(value, cap)


def caps() -> dict[str, int | None]:
    return {
        "max_steps": min(dify_config.STAFFOS_AGENT_MAX_STEPS_CAP, RUNTIME_MAX_STEPS),
        "max_tool_calls": dify_config.STAFFOS_AGENT_MAX_TOOL_CALLS_CAP or None,
        "max_total_tokens": None,
        "max_duration_seconds": dify_config.STAFFOS_AGENT_MAX_DURATION_CAP_SECONDS or None,
    }


def effective(own: LimitsPayload | None) -> dict[str, Any]:
    """What one turn is held to: the Agent's own limits under the deployment caps, and the guard."""
    own = own or LimitsPayload()
    steps = _capped(own.max_steps, min(dify_config.STAFFOS_AGENT_MAX_STEPS_CAP, RUNTIME_MAX_STEPS))
    return {
        "max_steps": steps,
        "max_tool_calls": _capped(own.max_tool_calls, dify_config.STAFFOS_AGENT_MAX_TOOL_CALLS_CAP),
        "max_total_tokens": own.max_total_tokens,
        "max_duration_seconds": _capped(own.max_duration_seconds, dify_config.STAFFOS_AGENT_MAX_DURATION_CAP_SECONDS),
        "loop_warn_threshold": dify_config.STAFFOS_AGENT_LOOP_WARN_THRESHOLD,
        "loop_stop_threshold": dify_config.STAFFOS_AGENT_LOOP_STOP_THRESHOLD,
    }


def _payload(row: AgentRunLimits | None) -> LimitsPayload | None:
    if row is None:
        return None
    return LimitsPayload(
        max_steps=row.max_steps,
        max_tool_calls=row.max_tool_calls,
        max_total_tokens=row.max_total_tokens,
        max_duration_seconds=row.max_duration_seconds,
    )


def read(*, tenant_id: str, agent_id: str) -> dict[str, Any]:
    with get_session_maker()() as session:
        row = session.scalar(
            select(AgentRunLimits).where(AgentRunLimits.tenant_id == tenant_id, AgentRunLimits.agent_id == agent_id)
        )
        own = _payload(row)
    return {
        "enabled": bool(dify_config.STAFFOS_AGENT_LIMITS_ENABLED),
        "own": (own or LimitsPayload()).model_dump(),
        "caps": caps(),
        "effective": effective(own),
    }


def write(*, tenant_id: str, agent_id: str, account_id: str, payload: LimitsPayload) -> dict[str, Any]:
    with get_session_maker().begin() as session:
        row = session.scalar(
            select(AgentRunLimits).where(AgentRunLimits.tenant_id == tenant_id, AgentRunLimits.agent_id == agent_id)
        )
        if row is None:
            row = AgentRunLimits(tenant_id=tenant_id, agent_id=agent_id, updated_by=account_id)
            session.add(row)
        row.max_steps = payload.max_steps
        row.max_tool_calls = payload.max_tool_calls
        row.max_total_tokens = payload.max_total_tokens
        row.max_duration_seconds = payload.max_duration_seconds
        row.updated_by = account_id
    return read(tenant_id=tenant_id, agent_id=agent_id)


def _own_limits(tenant_id: str, agent_id: str) -> LimitsPayload | None:
    with get_session_maker()() as session:
        return _payload(
            session.scalar(
                select(AgentRunLimits).where(AgentRunLimits.tenant_id == tenant_id, AgentRunLimits.agent_id == agent_id)
            )
        )


def append_limits_layer(layers: list[Any], *, metadata: dict[str, Any] | None = None) -> list[Any]:
    """Filter for ``agent_backend.run_layers``: add the ``staffos_limits`` layer to a run request.

    Reads the switch on every call, so turning it off takes effect without a restart. A request
    with no Agent in its metadata still gets the guard, with no limits of its own. A failure to read
    an Agent's limits is logged and the turn runs with the deployment caps -- a limits lookup must
    never be the reason an Agent cannot answer.
    """
    if not dify_config.STAFFOS_AGENT_LIMITS_ENABLED:
        return layers
    if any(getattr(layer, "name", None) == LAYER_NAME for layer in layers):
        return layers
    from dify_agent.protocol import RunLayerSpec

    metadata = metadata or {}
    tenant_id = metadata.get("tenant_id")
    agent_id = metadata.get("agent_id")
    own: LimitsPayload | None = None
    if isinstance(tenant_id, str) and isinstance(agent_id, str) and tenant_id and agent_id:
        try:
            own = _own_limits(tenant_id, agent_id)
        except Exception:
            logger.exception("staffos limits: could not read the limits of agent %s; using the caps", agent_id)
    return [*layers, RunLayerSpec(name=LAYER_NAME, config=effective(own))]


def register() -> None:
    hooks.filter_("agent_backend.run_layers")(append_limits_layer)
