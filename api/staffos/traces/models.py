"""One row per collected Agent run: its execution tree, and the totals read off it.

Upstream already collects these trees (``services.tracing``): spans arrive from the agent backend
into ``application_trace_batches``, the run's terminal fills in the outer tree, and ``deliver``
assembles one ``CanonicalTrace`` and hands it to an external provider. Those tables are a delivery
inbox -- seven days and they are gone -- and without a provider nothing is collected at all. This
table is where the same tree stays, in the deployment's own database, for as long as
``STAFFOS_AGENT_TRACE_RETENTION_DAYS`` says.

The row's id is the upstream ``ApplicationTraceRun`` id. That makes the copy idempotent -- a run
whose export is retried is assembled again, and the second write lands on the first -- and lets
the console find a trace from the same run lookup upstream's own status endpoint uses.

The spans are one JSON document rather than a row each. A trace is only ever read whole, by the
viewer and by whatever later checks a run's steps; the questions asked *across* traces (how many
failed tool calls, how many tokens) are answered by the totals here, computed once when the tree
is written. ``OPS_AGENT_TRACE_MAX_SPANS`` and ``OPS_AGENT_TRACE_MAX_BYTES`` bound the document.

Like every enterprise table it exists whether or not the feature is on (see ``ext_staffos``).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from libs.datetime_utils import naive_utc_now
from models.base import TypeBase
from models.types import StringUUID
from staffos.db_names import staffos_db_name


class AgentTrace(TypeBase, kw_only=True):
    __tablename__ = staffos_db_name("agent_traces")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("agent_trace_pkey")),
        sa.Index(staffos_db_name("agent_trace_app_idx"), "tenant_id", "app_id", "started_at"),
        sa.Index(staffos_db_name("agent_trace_source_idx"), "tenant_id", "source_kind", "source_id"),
        sa.Index(staffos_db_name("agent_trace_retention_idx"), "created_at"),
    )

    #: The upstream ``application_trace_runs.id`` this tree was assembled from.
    id: Mapped[str] = mapped_column(StringUUID)
    tenant_id: Mapped[str] = mapped_column(StringUUID)
    app_id: Mapped[str] = mapped_column(StringUUID)
    #: The first Agent that ran in it; null for a tree with no Agent invocation in it.
    agent_id: Mapped[str | None] = mapped_column(StringUUID)
    #: ``message``, ``workflow`` or ``node`` -- what upstream froze the collection against.
    source_kind: Mapped[str] = mapped_column(sa.String(16))
    source_id: Mapped[str] = mapped_column(StringUUID)
    session_id: Mapped[str] = mapped_column(sa.String(255))
    trace_id: Mapped[str] = mapped_column(sa.String(32))
    #: ``ok`` or ``error``, from the root span.
    status: Mapped[str] = mapped_column(sa.String(8))
    error: Mapped[str | None] = mapped_column(sa.Text)
    started_at: Mapped[datetime] = mapped_column(sa.DateTime)
    ended_at: Mapped[datetime] = mapped_column(sa.DateTime)
    duration_ms: Mapped[int] = mapped_column(sa.Integer)
    span_count: Mapped[int] = mapped_column(sa.Integer)
    llm_calls: Mapped[int] = mapped_column(sa.Integer)
    tool_calls: Mapped[int] = mapped_column(sa.Integer)
    tool_errors: Mapped[int] = mapped_column(sa.Integer)
    prompt_tokens: Mapped[int] = mapped_column(sa.Integer)
    completion_tokens: Mapped[int] = mapped_column(sa.Integer)
    total_tokens: Mapped[int] = mapped_column(sa.Integer)
    total_price: Mapped[Decimal | None] = mapped_column(sa.Numeric(precision=18, scale=7))
    currency: Mapped[str | None] = mapped_column(sa.String(16))
    #: Whether prompts, replies, tool arguments and results were kept when the run was collected.
    #: Cleared, together with that content, once ``STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS`` pass.
    content_captured: Mapped[bool] = mapped_column(sa.Boolean)
    #: The tree, parent before child: ``CanonicalSpan`` documents trimmed to what is read back.
    spans: Mapped[list[dict[str, Any]]] = mapped_column(sa.JSON)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime, default_factory=naive_utc_now, server_default=sa.func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime, default_factory=naive_utc_now, server_default=sa.func.current_timestamp()
    )
