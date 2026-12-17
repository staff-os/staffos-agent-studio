"""Turn a managed session's pinned Agent configuration into one Agent backend run request.

This is deliberately thin. Assembling a run request from an Agent Soul -- resolving the model,
building plugin and core tool layers, the knowledge layer, the shell layer, the ask-human layer,
validating snapshot compatibility -- already exists in
``core.app.apps.agent_app.runtime_request_builder`` and is well over a thousand lines once its
dependencies are counted. Reimplementing it for managed sessions would mean two builders that
have to be kept in agreement forever, and the second one would quietly fall behind the first
every time an Agent Soul grows a field.

So this adapts vocabulary rather than duplicating logic: a managed session is expressed as the
conversation-shaped context that builder already accepts.

Two substitutions are worth stating, because both look like placeholders and are not:

**``conversation_id`` is the session id.** The history layer is keyed by it, which is exactly
the continuity a managed session wants -- one session, one conversation thread.

**``user_id`` is the Agent's owner.** A managed session is started through an API credential,
and until those credentials carry an identity of their own there is no better answer than the
account that owns the Agent. It is a real account id, so credit attribution and audit both land
somewhere true rather than on a synthetic principal.
"""

from __future__ import annotations

from typing import Any

from dify_agent.protocol import CreateRunRequest
from dify_agent.protocol.snapshot import SessionSnapshot

from core.app.apps.agent_app.runtime_request_builder import (
    AgentAppRuntimeBuildContext,
    AgentAppRuntimeRequestBuilder,
    AgentAppRuntimeRequestBuildError,
)
from core.app.entities.app_invoke_entities import DifyRunContext, InvokeFrom, UserFrom
from libs.uuid_utils import uuidv7
from models.agent import Agent, AgentConfigSnapshot
from models.agent_config_entities import AgentSoulConfig


class ManagedRunRequestBuildError(Exception):
    """The session's pinned configuration cannot produce a runnable request."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def build_managed_run_request(
    *,
    tenant_id: str,
    session_id: str,
    agent: Agent,
    config_snapshot: AgentConfigSnapshot,
    backend_binding_ref: str,
    user_prompt: str,
    session_snapshot: SessionSnapshot | None,
    builder: AgentAppRuntimeRequestBuilder | None = None,
) -> tuple[CreateRunRequest, dict[str, Any]]:
    """Build the run request for one turn, plus the metadata worth logging with it."""
    soul = _agent_soul(config_snapshot)
    if soul.model is None:
        raise ManagedRunRequestBuildError(
            "agent_model_not_configured",
            "the agent configuration this session pinned has no model",
        )

    dify_context = DifyRunContext(
        tenant_id=tenant_id,
        # An Agent created from an app carries its app id; a roster Agent carries a hidden
        # backing app. Falling back to the Agent's own id keeps the field a stable, traceable
        # uuid for an Agent that has neither, rather than inventing one per turn.
        app_id=agent.backing_app_id or agent.app_id or agent.id,
        user_id=agent.created_by or agent.id,
        user_from=UserFrom.ACCOUNT,
        # The managed surface is reached with an API credential, so it is service-api traffic
        # for every purpose downstream cares about: rate accounting, log source, credit usage.
        invoke_from=InvokeFrom.SERVICE_API,
    )

    context = AgentAppRuntimeBuildContext(
        dify_context=dify_context,
        agent_id=agent.id,
        agent_config_snapshot_id=config_snapshot.id,
        agent_soul=soul,
        conversation_id=session_id,
        user_query=user_prompt,
        # Scoped to the turn, not the session: retrying a redelivered turn must be recognised as
        # the same work, while the next turn in the same session must not be.
        idempotency_key=str(uuidv7()),
        binding_id=session_id,
        backend_binding_ref=backend_binding_ref,
        session_snapshot=session_snapshot,
    )

    try:
        built = builder_or_default(builder).build(context)
    except AgentAppRuntimeRequestBuildError as exc:
        raise ManagedRunRequestBuildError(exc.error_code, str(exc)) from exc
    return built.request, built.metadata


def builder_or_default(builder: AgentAppRuntimeRequestBuilder | None) -> AgentAppRuntimeRequestBuilder:
    return builder or AgentAppRuntimeRequestBuilder()


def _agent_soul(config_snapshot: AgentConfigSnapshot) -> AgentSoulConfig:
    """Read the snapshot's Agent Soul, whatever shape the column handed back.

    ``JSONModelColumn`` normally returns the parsed model, but a row written by an older path
    can come back as a dict or a JSON string, and a managed session must not fail on a snapshot
    the Agent App can still run.
    """
    raw = config_snapshot.config_snapshot
    if isinstance(raw, AgentSoulConfig):
        return raw
    if isinstance(raw, dict):
        return AgentSoulConfig.model_validate(raw)
    if isinstance(raw, str) and raw:
        return AgentSoulConfig.model_validate_json(raw)
    raise ManagedRunRequestBuildError(
        "agent_config_unreadable",
        "the agent configuration this session pinned could not be read",
    )


__all__ = ["ManagedRunRequestBuildError", "build_managed_run_request"]
