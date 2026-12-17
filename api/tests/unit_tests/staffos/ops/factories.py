"""Row builders shared by the operations-overview tests.

Core inserts rather than ORM objects, for the reason the home tests give: half these models are
dataclass-mapped and would demand every unrelated column as a constructor argument. Each builder
fills in what the column constraints require and leaves the rest to the caller.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.account import Account, TenantAccountJoin
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource, AgentStatus, WorkflowAgentNodeBinding
from models.agent_config_entities import AgentSoulConfig, WorkflowNodeJobConfig
from models.evaluation import EvaluationRunItem
from models.human_input import HumanInputForm
from models.model import App, Message
from models.workflow import WorkflowNodeExecutionModel, WorkflowRun
from staffos.managed.models import ManagedSession, ManagedSessionTurn

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())
USER = str(uuid4())


def uuid() -> str:
    return str(uuid4())


def insert(session: Session, model: type, /, **values: object) -> None:
    session.execute(sa.insert(model.__table__).values(**values))


def app(session: Session, name: str, *, mode: str = "workflow", tenant_id: str = TENANT, at: datetime) -> str:
    app_id = uuid()
    insert(
        session,
        App,
        id=app_id,
        tenant_id=tenant_id,
        name=name,
        mode=mode,
        enable_site=True,
        enable_api=True,
        created_by=USER,
        created_at=at,
        updated_at=at,
    )
    return app_id


def agent(
    session: Session,
    name: str,
    *,
    tenant_id: str = TENANT,
    at: datetime,
    scope: AgentScope = AgentScope.ROSTER,
    with_app: bool = True,
) -> tuple[str, str | None]:
    """A roster agent with its Agent App, the way creation writes both. Returns (agent, app)."""
    app_id = app(session, name, mode="agent", tenant_id=tenant_id, at=at) if with_app else None
    agent_id = uuid()
    insert(
        session,
        Agent,
        id=agent_id,
        tenant_id=tenant_id,
        name=name,
        description="",
        role="",
        scope=scope,
        source=AgentSource.AGENT_APP,
        status=AgentStatus.ACTIVE,
        app_id=app_id,
        backing_app_id=app_id,
        created_by=USER,
        created_at=at,
        updated_at=at,
    )
    return agent_id, app_id


def message(
    session: Session,
    app_id: str,
    *,
    at: datetime,
    status: str = "normal",
    error: str | None = None,
    invoke_from: str = "web-app",
    latency: float = 1.0,
    tokens: tuple[int, int] = (10, 20),
    end_user: str | None = None,
    model: tuple[str, str] | None = None,
) -> None:
    insert(
        session,
        Message,
        id=uuid(),
        app_id=app_id,
        conversation_id=uuid(),
        inputs={},
        query="q",
        message={},
        message_tokens=tokens[0],
        message_unit_price=Decimal(0),
        message_price_unit=Decimal("0.001"),
        answer="a",
        answer_tokens=tokens[1],
        answer_unit_price=Decimal(0),
        answer_price_unit=Decimal("0.001"),
        provider_response_latency=latency,
        currency="USD",
        status=status,
        error=error,
        invoke_from=invoke_from,
        from_source="api",
        from_end_user_id=end_user,
        model_provider=model[0] if model else None,
        model_id=model[1] if model else None,
        created_at=at,
        updated_at=at,
    )


def workflow_run(
    session: Session,
    app_id: str,
    *,
    at: datetime,
    status: str = "succeeded",
    triggered_from: str = "app-run",
    type_: str = "workflow",
    elapsed: float = 2.0,
    tokens: int = 100,
    workflow_id: str | None = None,
    version: str = "v1",
    tenant_id: str = TENANT,
    created_by: str = USER,
) -> str:
    run_id = uuid()
    insert(
        session,
        WorkflowRun,
        id=run_id,
        tenant_id=tenant_id,
        app_id=app_id,
        workflow_id=workflow_id or uuid(),
        type=type_,
        triggered_from=triggered_from,
        version=version,
        status=status,
        elapsed_time=elapsed,
        total_tokens=tokens,
        created_by_role="end_user",
        created_by=created_by,
        created_at=at,
    )
    return run_id


def evaluation_item(session: Session, *, workflow_run_id: str, item_index: int = 1) -> None:
    """Mark a workflow run as one row of an upstream evaluation run (``EvaluationRunItem``)."""
    insert(
        session,
        EvaluationRunItem,
        id=uuid(),
        evaluation_run_id=uuid(),
        workflow_run_id=workflow_run_id,
        item_index=item_index,
        status="completed",
    )


def agent_binding(
    session: Session, *, app_id: str, workflow_id: str, version: str, node_id: str, agent_id: str, at: datetime
) -> None:
    insert(
        session,
        WorkflowAgentNodeBinding,
        id=uuid(),
        tenant_id=TENANT,
        app_id=app_id,
        workflow_id=workflow_id,
        workflow_version=version,
        node_id=node_id,
        binding_type="roster_agent",
        agent_id=agent_id,
        node_job_config=WorkflowNodeJobConfig(),
        created_at=at,
        updated_at=at,
    )


def node_execution(
    session: Session,
    *,
    run_id: str,
    app_id: str,
    workflow_id: str,
    node_id: str,
    at: datetime,
    status: str = "succeeded",
    elapsed: float = 3.0,
    metadata: str | None = None,
    node_type: str = "agent",
    process_data: str | None = None,
) -> None:
    insert(
        session,
        WorkflowNodeExecutionModel,
        id=uuid(),
        tenant_id=TENANT,
        app_id=app_id,
        workflow_id=workflow_id,
        triggered_from="workflow-run",
        workflow_run_id=run_id,
        index=1,
        node_id=node_id,
        node_type=node_type,
        title=node_type,
        status=status,
        elapsed_time=elapsed,
        execution_metadata=metadata,
        process_data=process_data,
        created_by_role="end_user",
        created_by=USER,
        created_at=at,
    )


def managed_session(
    session: Session,
    agent_id: str,
    *,
    at: datetime,
    status: str = "idle",
    stop_reason: str | None = None,
    title: str = "",
) -> str:
    session_id = uuid()
    insert(
        session,
        ManagedSession,
        id=session_id,
        tenant_id=TENANT,
        agent_id=agent_id,
        agent_config_version_id=uuid(),
        agent_config_version_kind="snapshot",
        status=status,
        stop_reason=stop_reason,
        title=title,
        created_at=at,
        updated_at=at,
    )
    return session_id


def managed_turn(session: Session, session_id: str, *, at: datetime, done_at: datetime, state: str) -> None:
    insert(
        session,
        ManagedSessionTurn,
        id=uuid(),
        tenant_id=TENANT,
        session_id=session_id,
        state=state,
        created_at=at,
        updated_at=done_at,
    )


def human_input_form(session: Session, app_id: str, *, at: datetime, expires: datetime) -> None:
    insert(
        session,
        HumanInputForm,
        id=uuid(),
        tenant_id=TENANT,
        app_id=app_id,
        form_kind="runtime",
        node_id="n1",
        form_definition="{}",
        rendered_content="",
        status="waiting",
        expiration_time=expires,
        created_at=at,
        updated_at=at,
    )


def config_snapshot(session: Session, agent_id: str, *, provider: str, model: str, at: datetime) -> str:
    snapshot_id = uuid()
    insert(
        session,
        AgentConfigSnapshot,
        id=snapshot_id,
        tenant_id=TENANT,
        agent_id=agent_id,
        version=1,
        config_snapshot=AgentSoulConfig.model_validate(
            {"model": {"plugin_id": "langgenius/openai", "model_provider": provider, "model": model}}
        ),
        created_at=at,
        updated_at=at,
    )
    return snapshot_id


def account(
    session: Session,
    name: str,
    *,
    role: str,
    tenant_id: str = TENANT,
    language: str = "zh-Hans",
    status: str = "active",
    at: datetime,
) -> str:
    account_id = uuid()
    insert(
        session,
        Account,
        id=account_id,
        name=name,
        email=f"{account_id[:8]}@example.com",
        interface_language=language,
        status=status,
        last_active_at=at,
        created_at=at,
        updated_at=at,
    )
    insert(
        session,
        TenantAccountJoin,
        id=uuid(),
        tenant_id=tenant_id,
        account_id=account_id,
        role=role,
        current=True,
        created_at=at,
        updated_at=at,
    )
    return account_id
