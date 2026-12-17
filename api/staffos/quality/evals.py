"""Case sets and repeated evaluation runs for an Agent, on top of upstream's Evaluation.

Everything that executes is upstream's: a repeated run is one ordinary ``EvaluationService`` run,
started with the Agent's saved evaluation settings (judge model, metrics, judgment conditions)
and a dataset file in which every case appears ``repeats`` times (``staffos.quality.datasets``).
This module only builds that file, remembers how its rows map back to cases, and reads upstream's
per-row results into a report (``staffos.quality.scoring``).

Upstream pins the Agent's *published* configuration when a run starts, so comparing two versions
means running a group, publishing, and running another; the groups record which snapshot each
ran against.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs import dify_config
from core.db.session_factory import get_session_maker
from core.evaluation.entities.evaluation_entity import EvaluationRunRequest
from extensions.ext_storage import storage
from models.account import Account
from models.agent import Agent
from models.evaluation import EvaluationRun, EvaluationRunItem, EvaluationRunItemStatus, EvaluationRunStatus
from models.model import Message
from services.evaluation_service import EvaluationService
from services.feature_service import FeatureService
from services.file_service import FileService
from staffos.quality import assertions as assertion_rules
from staffos.quality import datasets, scoring
from staffos.quality.models import AgentEvalCase, AgentEvalRunGroup

AGENT_TARGET = "agents"
MAX_CASES = 500
_TERMINAL = frozenset({EvaluationRunStatus.COMPLETED, EvaluationRunStatus.FAILED, EvaluationRunStatus.CANCELLED})


class QualityError(Exception):
    """A request this layer refuses; ``code`` and the message are safe to show."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class CasePayload(BaseModel):
    query: str = Field(min_length=1, max_length=20_000)
    expected_output: str | None = Field(default=None, max_length=20_000)
    success_criteria: list[str] = Field(default_factory=list, max_length=20)


class GroupPayload(BaseModel):
    name: str = Field(default="", max_length=255)
    repeats: int = Field(default=3, ge=1, le=datasets.MAX_REPEATS)
    source: str = Field(default="cases", pattern="^(cases|upstream_run)$")
    upstream_run_id: str | None = None
    assertions: list[dict[str, Any]] = Field(default_factory=list)


# ---- helpers ---------------------------------------------------------------------------------


def _require_agent(session: Session, tenant_id: str, agent_id: str) -> Agent:
    agent = session.scalar(select(Agent).where(Agent.id == agent_id, Agent.tenant_id == tenant_id))
    if agent is None:
        raise QualityError("agent_not_found", "Agent not found.", 404)
    return agent


def require_agent(*, tenant_id: str, agent_id: str) -> None:
    """Refuse with ``agent_not_found`` unless the Agent is in the workspace."""
    with get_session_maker()() as session:
        _require_agent(session, tenant_id, agent_id)


def _require_evaluation(tenant_id: str) -> None:
    if not FeatureService.can_use_evaluation(tenant_id):
        raise QualityError("evaluation_unavailable", "Evaluation is not available on this deployment.", 404)


def _case_dict(case: AgentEvalCase) -> dict[str, Any]:
    return {
        "id": case.id,
        "query": case.query,
        "expected_output": case.expected_output,
        "success_criteria": list(case.success_criteria or []),
        "source": case.source,
        "source_ref": case.source_ref,
        "created_at": case.created_at.isoformat(),
    }


# ---- cases ------------------------------------------------------------------------------------


def list_cases(*, tenant_id: str, agent_id: str) -> list[dict[str, Any]]:
    with get_session_maker()() as session:
        _require_agent(session, tenant_id, agent_id)
        rows = session.scalars(
            select(AgentEvalCase)
            .where(AgentEvalCase.tenant_id == tenant_id, AgentEvalCase.agent_id == agent_id)
            .order_by(AgentEvalCase.created_at.asc())
        ).all()
        return [_case_dict(row) for row in rows]


def _count_cases(session: Session, tenant_id: str, agent_id: str) -> int:
    return len(
        session.scalars(
            select(AgentEvalCase.id).where(AgentEvalCase.tenant_id == tenant_id, AgentEvalCase.agent_id == agent_id)
        ).all()
    )


def create_case(
    *,
    tenant_id: str,
    agent_id: str,
    account_id: str,
    payload: CasePayload,
    source: str = "manual",
    source_ref: str | None = None,
) -> dict[str, Any]:
    with get_session_maker().begin() as session:
        _require_agent(session, tenant_id, agent_id)
        if _count_cases(session, tenant_id, agent_id) >= MAX_CASES:
            raise QualityError("too_many_cases", f"An Agent keeps at most {MAX_CASES} cases.")
        case = AgentEvalCase(
            tenant_id=tenant_id,
            agent_id=agent_id,
            query=payload.query,
            expected_output=payload.expected_output or None,
            success_criteria=[item.strip() for item in payload.success_criteria if item.strip()],
            source=source,
            source_ref=source_ref,
            created_by=account_id,
        )
        session.add(case)
        session.flush()
        return _case_dict(case)


def update_case(*, tenant_id: str, agent_id: str, case_id: str, payload: CasePayload) -> dict[str, Any]:
    with get_session_maker().begin() as session:
        case = session.scalar(
            select(AgentEvalCase).where(
                AgentEvalCase.id == case_id, AgentEvalCase.tenant_id == tenant_id, AgentEvalCase.agent_id == agent_id
            )
        )
        if case is None:
            raise QualityError("case_not_found", "Case not found.", 404)
        case.query = payload.query
        case.expected_output = payload.expected_output or None
        case.success_criteria = [item.strip() for item in payload.success_criteria if item.strip()]
        session.flush()
        return _case_dict(case)


def delete_case(*, tenant_id: str, agent_id: str, case_id: str) -> None:
    with get_session_maker().begin() as session:
        case = session.scalar(
            select(AgentEvalCase).where(
                AgentEvalCase.id == case_id, AgentEvalCase.tenant_id == tenant_id, AgentEvalCase.agent_id == agent_id
            )
        )
        if case is None:
            raise QualityError("case_not_found", "Case not found.", 404)
        session.delete(case)


def case_from_message(
    *, tenant_id: str, agent_id: str, app_id: str, message_id: str, account_id: str, keep_answer: bool
) -> dict[str, Any]:
    """Turn one message of the Agent's logs into a case: its question, and optionally its answer.

    The answer is offered as the expected output only when asked for -- a logged answer is what the
    Agent said, not necessarily what it should have said, and a bad answer copied in as the
    reference teaches the judge the wrong thing.
    """
    with get_session_maker()() as session:
        message = session.scalar(select(Message).where(Message.id == message_id, Message.app_id == app_id))
        if message is None:
            raise QualityError("message_not_found", "Message not found.", 404)
        query = (message.query or "").strip()
        answer = message.answer if keep_answer else None
    if not query:
        raise QualityError("message_without_query", "The message has no question to evaluate.")
    return create_case(
        tenant_id=tenant_id,
        agent_id=agent_id,
        account_id=account_id,
        payload=CasePayload(query=query[:20_000], expected_output=answer[:20_000] if answer else None),
        source="message",
        source_ref=message_id,
    )


# ---- repeated runs ----------------------------------------------------------------------------


def _source_rows(session: Session, *, tenant_id: str, agent_id: str, payload: GroupPayload) -> tuple[list, str]:
    if payload.source == "cases":
        cases = session.scalars(
            select(AgentEvalCase)
            .where(AgentEvalCase.tenant_id == tenant_id, AgentEvalCase.agent_id == agent_id)
            .order_by(AgentEvalCase.created_at.asc())
        ).all()
        rows = datasets.cases_to_rows(
            [
                datasets.CaseRow(
                    query=case.query, expected_output=case.expected_output, success_criteria=case.success_criteria
                )
                for case in cases
            ]
        )
        return rows, "cases"

    if not payload.upstream_run_id:
        raise QualityError("upstream_run_required", "Choose the evaluation run whose dataset to repeat.")
    run = session.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == payload.upstream_run_id,
            EvaluationRun.tenant_id == tenant_id,
            EvaluationRun.target_type == AGENT_TARGET,
            EvaluationRun.target_id == agent_id,
        )
    )
    if run is None or not run.dataset_file_id:
        raise QualityError("upstream_run_not_found", "That evaluation run, or its dataset, is not found.", 404)
    upload = EvaluationService.get_dataset_upload_file(session, tenant_id, run.dataset_file_id)
    if upload is None:
        raise QualityError("upstream_run_not_found", "That evaluation run's dataset file is gone.", 404)
    return datasets.read_rows(storage.load_once(upload.key), upload.name), upload.name.rsplit(".", 1)[0]


def start_group(*, tenant_id: str, agent_id: str, account_id: str, payload: GroupPayload) -> dict[str, Any]:
    _require_evaluation(tenant_id)
    try:
        rules = assertion_rules.parse(payload.assertions)
    except ValueError as exc:
        raise QualityError("invalid_assertions", str(exc)) from exc

    session_maker = get_session_maker()
    with session_maker() as session:
        _require_agent(session, tenant_id, agent_id)
        account = session.get(Account, account_id)
        if account is None:
            raise QualityError("account_not_found", "Account not found.", 404)
        try:
            rows, stem = _source_rows(session, tenant_id=tenant_id, agent_id=agent_id, payload=payload)
            expanded = datasets.expand(
                rows, repeats=payload.repeats, max_rows=dify_config.EVALUATION_MAX_DATASET_ROWS, stem=stem
            )
        except datasets.DatasetError as exc:
            raise QualityError("invalid_dataset", str(exc)) from exc

        upload = FileService(session_maker).upload_file(
            filename=expanded.filename,
            content=expanded.content,
            mimetype="text/csv",
            user=account,
            tenant_id=tenant_id,
        )
        # Upstream's own admission: saved settings, judge, concurrency limit, dispatch. Its
        # refusals (no saved settings, too many runs) propagate for the controller to map.
        run = EvaluationService.start_evaluation_run(
            session=session,
            tenant_id=tenant_id,
            target_type=AGENT_TARGET,
            target_id=agent_id,
            account_id=account_id,
            dataset_file_content=expanded.content,
            dataset_filename=expanded.filename,
            run_request=EvaluationRunRequest(file_id=upload.id),
        )
        group = AgentEvalRunGroup(
            tenant_id=tenant_id,
            agent_id=agent_id,
            evaluation_run_id=run.id,
            agent_config_snapshot_id=run.target_agent_config_snapshot_id,
            name=payload.name.strip(),
            repeats=payload.repeats,
            dataset_source=payload.source,
            dataset_digest=expanded.digest,
            case_count=expanded.case_count,
            index_map={str(index): [case, attempt] for index, (case, attempt) in expanded.index_map.items()},
            case_labels={str(case): label for case, label in expanded.case_labels.items()},
            assertions=[rule.model_dump() for rule in rules],
            created_by=account_id,
        )
        session.add(group)
        session.commit()
        return _group_head(group, run)


def _group_head(group: AgentEvalRunGroup, run: EvaluationRun | None) -> dict[str, Any]:
    summary = group.summary or {}
    return {
        "id": group.id,
        "name": group.name,
        "evaluation_run_id": group.evaluation_run_id,
        "agent_config_snapshot_id": group.agent_config_snapshot_id,
        "repeats": group.repeats,
        "dataset_source": group.dataset_source,
        "dataset_digest": group.dataset_digest,
        "case_count": group.case_count,
        "assertions": group.assertions,
        "run_status": str(run.status) if run is not None else "missing",
        "progress": {
            "total": run.total_items if run is not None else 0,
            "completed": run.completed_items if run is not None else 0,
            "failed": run.failed_items if run is not None else 0,
        },
        "pass_at_k": summary.get("pass_at_k"),
        "pass_hat_k": summary.get("pass_hat_k"),
        "created_at": group.created_at.isoformat(),
    }


def list_groups(*, tenant_id: str, agent_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with get_session_maker()() as session:
        _require_agent(session, tenant_id, agent_id)
        groups = session.scalars(
            select(AgentEvalRunGroup)
            .where(AgentEvalRunGroup.tenant_id == tenant_id, AgentEvalRunGroup.agent_id == agent_id)
            .order_by(AgentEvalRunGroup.created_at.desc())
            .limit(limit)
        ).all()
        runs: dict[str, EvaluationRun] = {}
        if groups:
            run_ids = [group.evaluation_run_id for group in groups]
            runs = {run.id: run for run in session.scalars(select(EvaluationRun).where(EvaluationRun.id.in_(run_ids)))}
        return [_group_head(group, runs.get(group.evaluation_run_id)) for group in groups]


def _attempt_rows(session: Session, run_id: str) -> list[scoring.AttemptRow]:
    items: Sequence[EvaluationRunItem] = session.scalars(
        select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == run_id)
    ).all()
    rows: list[scoring.AttemptRow] = []
    for item in items:
        tool_calls = None
        if item.target_result_json:
            try:
                parsed = json.loads(item.target_result_json)
                raw_calls = parsed.get("tool_calls") if isinstance(parsed, dict) else None
                tool_calls = raw_calls if isinstance(raw_calls, list) else None
            except json.JSONDecodeError:
                tool_calls = None
        rows.append(
            scoring.AttemptRow(
                item_index=item.item_index,
                completed=item.status == EvaluationRunItemStatus.COMPLETED,
                error=item.error,
                judgment=item.judgment_dict or None,
                overall_score=item.overall_score,
                tool_calls=tool_calls,
            )
        )
    return rows


def _report(session: Session, group: AgentEvalRunGroup) -> tuple[dict[str, Any], EvaluationRun | None]:
    run = session.get(EvaluationRun, group.evaluation_run_id)
    if group.summary is not None:
        return group.summary, run
    summary = scoring.summarize(
        index_map={int(key): (value[0], value[1]) for key, value in group.index_map.items()},
        case_labels={int(key): value for key, value in group.case_labels.items()},
        repeats=group.repeats,
        rows=_attempt_rows(session, group.evaluation_run_id),
        rules=assertion_rules.parse(group.assertions),
    )
    if run is not None and run.status in _TERMINAL:
        # Finished runs no longer change: keep the report, so reading it is one row.
        group.summary = summary
        session.commit()
    return summary, run


def _load_group(session: Session, tenant_id: str, agent_id: str, group_id: str) -> AgentEvalRunGroup:
    group = session.scalar(
        select(AgentEvalRunGroup).where(
            AgentEvalRunGroup.id == group_id,
            AgentEvalRunGroup.tenant_id == tenant_id,
            AgentEvalRunGroup.agent_id == agent_id,
        )
    )
    if group is None:
        raise QualityError("group_not_found", "Repeated evaluation not found.", 404)
    return group


def group_detail(*, tenant_id: str, agent_id: str, group_id: str) -> dict[str, Any]:
    with get_session_maker()() as session:
        group = _load_group(session, tenant_id, agent_id, group_id)
        summary, run = _report(session, group)
        return {**_group_head(group, run), "summary": summary, "error": run.error if run is not None else None}


def compare_groups(*, tenant_id: str, agent_id: str, base_id: str, head_id: str) -> dict[str, Any]:
    with get_session_maker()() as session:
        base = _load_group(session, tenant_id, agent_id, base_id)
        head = _load_group(session, tenant_id, agent_id, head_id)
        base_summary, base_run = _report(session, base)
        head_summary, head_run = _report(session, head)
        result = scoring.compare(base_summary, head_summary, same_dataset=base.dataset_digest == head.dataset_digest)
        return {**result, "base_group": _group_head(base, base_run), "head_group": _group_head(head, head_run)}
