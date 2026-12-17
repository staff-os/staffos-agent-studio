"""Tables behind Agent quality: case sets, repeated evaluation runs, and per-Agent run limits.

Upstream's Evaluation keeps no dataset of its own -- each run is started from an uploaded CSV or
XLSX file and remembers only that file. So the questions this layer answers need three tables:

* ``staffos_agent_eval_cases`` -- an Agent's own case set, grown by hand or from a message in its
  logs, from which a run's dataset file is generated.
* ``staffos_agent_eval_run_groups`` -- one repeated evaluation: a single upstream run whose dataset
  holds every case ``repeats`` times, plus the map from each expanded row back to its case and
  attempt. pass@k, pass^k and the version comparison are read off it.
* ``staffos_agent_limits`` -- how far one turn of an Agent may go.

Like every enterprise table they exist whether or not the features are on (see ``ext_staffos``).
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from models.base import DefaultFieldsDCMixin, TypeBase
from models.types import LongText, StringUUID
from staffos.db_names import staffos_db_name


class AgentEvalCase(DefaultFieldsDCMixin, TypeBase, kw_only=True):
    __tablename__ = staffos_db_name("agent_eval_cases")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_eval_case_pkey")),
        sa.Index(staffos_db_name("agent_eval_case_agent_idx"), "tenant_id", "agent_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID)
    agent_id: Mapped[str] = mapped_column(StringUUID)
    query: Mapped[str] = mapped_column(LongText)
    expected_output: Mapped[str | None] = mapped_column(LongText, default=None)
    #: One requirement per entry; written to the dataset's ``success_criteria`` column.
    success_criteria: Mapped[list[str]] = mapped_column(sa.JSON, default_factory=list)
    #: ``manual`` or ``message``.
    source: Mapped[str] = mapped_column(sa.String(16), default="manual")
    #: The message a case was taken from, when ``source`` is ``message``.
    source_ref: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    created_by: Mapped[str] = mapped_column(StringUUID)


class AgentEvalRunGroup(DefaultFieldsDCMixin, TypeBase, kw_only=True):
    __tablename__ = staffos_db_name("agent_eval_run_groups")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_eval_run_group_pkey")),
        sa.Index(staffos_db_name("agent_eval_run_group_agent_idx"), "tenant_id", "agent_id", "created_at"),
        sa.Index(staffos_db_name("agent_eval_run_group_run_idx"), "evaluation_run_id"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID)
    agent_id: Mapped[str] = mapped_column(StringUUID)
    #: The upstream ``evaluation_runs.id`` that executes every attempt.
    evaluation_run_id: Mapped[str] = mapped_column(StringUUID)
    #: The Agent configuration snapshot upstream pinned for the run.
    agent_config_snapshot_id: Mapped[str | None] = mapped_column(StringUUID, default=None)
    name: Mapped[str] = mapped_column(sa.String(255), default="")
    repeats: Mapped[int] = mapped_column(sa.Integer)
    #: ``cases`` (the Agent's case set) or ``upstream_run`` (an earlier run's dataset file).
    dataset_source: Mapped[str] = mapped_column(sa.String(16))
    #: sha256 of the dataset before expansion: two groups compare cleanly only when these match.
    dataset_digest: Mapped[str] = mapped_column(sa.String(64))
    case_count: Mapped[int] = mapped_column(sa.Integer)
    #: ``{"<expanded index>": [<case index>, <attempt>]}``; keys are strings because JSON says so.
    index_map: Mapped[dict[str, list[int]]] = mapped_column(sa.JSON)
    #: ``{"<case index>": "<query>"}`` -- a label for each case, so reports need not reread files.
    case_labels: Mapped[dict[str, str]] = mapped_column(sa.JSON)
    #: Deterministic process assertions applied to every attempt; see ``staffos.quality.assertions``.
    assertions: Mapped[list[dict[str, Any]]] = mapped_column(sa.JSON, default_factory=list)
    #: Cached report once the upstream run has finished; null while it is going.
    summary: Mapped[dict[str, Any] | None] = mapped_column(sa.JSON, default=None)
    created_by: Mapped[str] = mapped_column(StringUUID)


class AgentRunLimits(DefaultFieldsDCMixin, TypeBase, kw_only=True):
    __tablename__ = staffos_db_name("agent_limits")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_limits_pkey")),
        sa.UniqueConstraint("tenant_id", "agent_id", name=staffos_db_name("agent_limits_agent_unique")),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID)
    agent_id: Mapped[str] = mapped_column(StringUUID)
    #: Null means "no limit of the Agent's own" -- the deployment cap still applies.
    max_steps: Mapped[int | None] = mapped_column(sa.Integer, default=None)
    max_tool_calls: Mapped[int | None] = mapped_column(sa.Integer, default=None)
    max_total_tokens: Mapped[int | None] = mapped_column(sa.Integer, default=None)
    max_duration_seconds: Mapped[int | None] = mapped_column(sa.Integer, default=None)
    updated_by: Mapped[str] = mapped_column(StringUUID)
