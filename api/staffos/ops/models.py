"""Tables behind the operations overview.

``staffos_ops_hourly_stats`` -- hourly run statistics. One row is one workspace, one UTC hour, one
subject (an app or an agent) and one source. It is a *derived* table -- every row can be rebuilt
from ``messages``, ``workflow_runs``, the workflow agent-node executions and the Managed Agents turn
ledger, and ``staffos.ops.rollup`` does exactly that, by deleting a range of hours and writing it
again. Nothing else writes here, and losing the table loses nothing but the time it takes to
backfill it.

Why a table at all, rather than querying the sources on every page load: ``messages`` carries no
``tenant_id`` and is indexed by ``app_id`` alone, so a workspace-wide trend over 30 days is a scan
of every app's messages each time somebody opens the page. Folding them into hours once makes
every read on the overview a range scan of a few thousand rows.

Latency percentiles cannot be added up across rows, so each row keeps a fixed-bucket histogram
(``staffos.ops.histogram``) instead of a P95, and any range is answered by merging histograms.

``staffos_ops_model_hourly_stats`` -- the same, per model instead of per subject, and just as
derived (``staffos.ops.model_usage``).

``staffos_ops_alerts`` and ``staffos_ops_settings`` are the two that hold state of their own: the
history of each alert (when it started, who took it, until when it is silenced, when it cleared)
and each workspace's thresholds and notification choices. See ``staffos.ops.alert_store``.

Like every other enterprise table these exist whether or not the surface is switched on; see
``staffos/managed/models.py`` for why schema never follows a feature flag.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import AdjustedJSON, StringUUID
from staffos.db_names import staffos_db_name


class OpsSubjectType(StrEnum):
    """What a row is about. Agents are one subject however they were called -- from their own
    chat, inside a workflow, or through a managed session -- and the source tells those apart."""

    APP = "app"
    AGENT = "agent"


class OpsSource(StrEnum):
    """How the run was started.

    ``WORKFLOW`` is the odd one out: an agent node running inside a workflow. That workflow's own
    run is already counted against the workflow app, so these rows are kept out of every
    workspace total and only show up on the agent itself. Every other source is a top-level run.
    """

    APP = "app"
    TRIGGER = "trigger"
    MANAGED = "managed"
    WORKFLOW = "workflow"
    DEBUGGER = "debugger"


#: Sources that count towards the workspace totals. ``DEBUGGER`` is top-level too, but is left
#: out by default and only added back when the caller asks for it.
TOP_LEVEL_SOURCES: tuple[OpsSource, ...] = (OpsSource.APP, OpsSource.TRIGGER, OpsSource.MANAGED, OpsSource.DEBUGGER)
DEFAULT_SOURCES: tuple[OpsSource, ...] = (OpsSource.APP, OpsSource.TRIGGER, OpsSource.MANAGED, OpsSource.WORKFLOW)


class OpsHourlyStat(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("ops_hourly_stats")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_hourly_stat_pkey")),
        UniqueConstraint(
            "tenant_id",
            "bucket_start",
            "subject_type",
            "subject_id",
            "source",
            name=staffos_db_name("ops_hourly_stat_unique"),
        ),
        # The rollup deletes a range of hours across every workspace before writing it again.
        Index(staffos_db_name("ops_hourly_stat_bucket_idx"), "bucket_start"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    #: Start of the hour, naive UTC like every other timestamp in the schema.
    bucket_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    runs: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    succeeded: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    failed: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    stopped: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    paused: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    #: Seconds, summed, for the mean. The histogram below is what percentiles come from.
    latency_sum: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0, server_default="0")
    latency_hist: Mapped[list[int] | None] = mapped_column(AdjustedJSON, nullable=True)
    total_tokens: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0, server_default="0")


class OpsModelSource(StrEnum):
    """Model calls are split only by whether they were debugging; who started them is the
    subject table's business."""

    RUN = "run"
    DEBUGGER = "debugger"


class OpsModelHourlyStat(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("ops_model_hourly_stats")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_model_hourly_stat_pkey")),
        UniqueConstraint(
            "tenant_id",
            "bucket_start",
            "provider",
            "model",
            "source",
            name=staffos_db_name("ops_model_hourly_stat_unique"),
        ),
        Index(staffos_db_name("ops_model_hourly_stat_bucket_idx"), "bucket_start"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    bucket_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    #: As the model runtime names it, e.g. ``langgenius/openai_api_compatible/openai_api_compatible``.
    provider: Mapped[str] = mapped_column(String(255), nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    calls: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    failed: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    latency_sum: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0, server_default="0")
    latency_hist: Mapped[list[int] | None] = mapped_column(AdjustedJSON, nullable=True)
    total_tokens: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0, server_default="0")


class OpsAlert(DefaultFieldsMixin, Base):
    """One occurrence of an alert, from the first evaluation that raised it to the first that did not.

    ``fingerprint`` says which condition it is -- the rule plus whatever it is about (a subject, a
    run, a queue, a component) -- and at most one row per fingerprint is open (``resolved_at`` is
    null) at a time. When the condition returns after clearing, that is a new row: the history
    shows it happened twice. A silence outlives the occurrence it was set on (``alert_store``
    carries it over), because "stop telling me about this for a day" means the condition, not the
    row.
    """

    __tablename__ = staffos_db_name("ops_alerts")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_alert_pkey")),
        Index(staffos_db_name("ops_alert_tenant_fingerprint_idx"), "tenant_id", "fingerprint"),
        Index(staffos_db_name("ops_alert_tenant_resolved_idx"), "tenant_id", "resolved_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The alert as last evaluated: ``subject`` and ``values``, for rendering it once it has cleared.
    detail: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    silenced_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    silenced_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class OpsSettings(DefaultFieldsMixin, Base):
    """A workspace's alert thresholds and notification choices. No row means every default."""

    __tablename__ = staffos_db_name("ops_settings")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("ops_settings_pkey")),
        UniqueConstraint("tenant_id", name=staffos_db_name("ops_settings_tenant_unique")),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    #: Only the thresholds somebody changed; the rest follow the defaults in ``staffos.ops.settings``.
    thresholds: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    notify_enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False, server_default=sa.false())
    notify_min_severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="critical", server_default=sa.text("'critical'")
    )
    #: Account ids; null means every owner and admin of the workspace, whoever they are at the time.
    notify_recipients: Mapped[list[str] | None] = mapped_column(AdjustedJSON, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
