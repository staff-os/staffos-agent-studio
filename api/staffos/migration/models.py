"""Tables behind resource migration: tasks, their logs, and the lineage map.

Three tables, and the third is the one that is easy to leave out:

``staffos_migration_tasks``
    One export or one import. The row is the system of record for the task -- the Celery message
    carries only its id -- so a page reloaded mid-run, or opened a week later, reads the same
    state the worker wrote. The package itself lives in storage; the row keeps its key.

``staffos_migration_task_logs``
    The execution log, one row per line, numbered per task. Listed with ``after=<seq>`` so the
    console can follow a running task by polling without re-reading what it already has, and so
    the log survives the worker that wrote it.

``staffos_migration_resource_maps``
    Which resource in this workspace a resource from some other workspace became. Without it, the
    second import of the same package could only match by name -- and a renamed app, or one whose
    id could not be kept because it was taken, would be created a second time instead of updated.
    Keyed by the *source tenant* as well as the source id, because two environments can each hold
    a resource with the same id when one was itself migrated from the other.

Like every other enterprise table, these exist whether or not the surface is switched on; see
``staffos/managed/models.py`` for why schema never follows a feature flag.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import AdjustedJSON, EnumText, LongText, StringUUID
from staffos.db_names import staffos_db_name


class MigrationTaskKind(StrEnum):
    EXPORT = "export"
    IMPORT = "import"


class MigrationTaskStatus(StrEnum):
    """Lifecycle of one task.

    ``ANALYZED`` exists for imports only: the package is uploaded and compared against this
    workspace, and the task waits for somebody to choose what happens on each conflict. Nothing
    has been written to the workspace yet, which is why discarding it is ``CANCELLED`` rather than
    a failure.

    ``PARTIAL`` is a finished task in which at least one resource failed and at least one did not.
    It is its own state because it asks for something different from both neighbours: the reader
    has to open the log to see which ones, but nothing needs to be rolled back.
    """

    PENDING = "pending"
    ANALYZED = "analyzed"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINISHED_STATUSES = frozenset(
    {
        MigrationTaskStatus.SUCCEEDED,
        MigrationTaskStatus.PARTIAL,
        MigrationTaskStatus.FAILED,
        MigrationTaskStatus.CANCELLED,
    }
)


class MigrationLogLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class MigrationTask(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("migration_tasks")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_task_pkey")),
        Index(staffos_db_name("migration_task_tenant_created_idx"), "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    kind: Mapped[MigrationTaskKind] = mapped_column(EnumText(MigrationTaskKind, length=16), nullable=False)
    status: Mapped[MigrationTaskStatus] = mapped_column(EnumText(MigrationTaskStatus, length=16), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    #: What was asked for: the selection and options of an export, the strategies of an import.
    options: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    #: What the task worked out before acting: the resolved closure of an export, the analysis of
    #: an import. Kept after the run so the log can be read against what was planned.
    plan: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    #: The outcome per resource, plus counts.
    summary: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    progress: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    #: The package this task produced (export) or was given (import).
    package_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    package_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    package_size: Mapped[int | None] = mapped_column(sa.BigInteger, nullable=True)
    #: An import that overwrites anything first exports what it is about to overwrite, so the
    #: previous state can be restored by importing this package.
    backup_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    backup_size: Mapped[int | None] = mapped_column(sa.BigInteger, nullable=True)
    error: Mapped[str | None] = mapped_column(LongText, nullable=True)
    #: The next log line's number. Bumped by the single worker that owns a running task.
    log_seq: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MigrationTaskLog(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("migration_task_logs")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_task_log_pkey")),
        sa.UniqueConstraint("task_id", "seq", name=staffos_db_name("migration_task_log_seq_unique")),
    )

    task_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    seq: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    level: Mapped[MigrationLogLevel] = mapped_column(EnumText(MigrationLogLevel, length=16), nullable=False)
    message: Mapped[str] = mapped_column(LongText, nullable=False)
    #: ``<type>:<source id>`` of the resource the line is about, when it is about one.
    resource_key: Mapped[str | None] = mapped_column(String(255), nullable=True)


class MigrationResourceMap(DefaultFieldsMixin, Base):
    __tablename__ = staffos_db_name("migration_resource_maps")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("migration_resource_map_pkey")),
        sa.UniqueConstraint(
            "tenant_id",
            "resource_type",
            "source_tenant_id",
            "source_id",
            name=staffos_db_name("migration_resource_map_unique"),
        ),
        sa.Index(
            staffos_db_name("migration_resource_map_origin_idx"),
            "tenant_id",
            "resource_type",
            "origin_tenant_id",
            "origin_id",
        ),
        sa.Index(staffos_db_name("migration_resource_map_target_idx"), "tenant_id", "resource_type", "target_id"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    last_task_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    #: The resource's first environment (``package.ResourceOrigin``); null on rows written before
    #: origins were recorded, where the source is the origin as far as anyone knows.
    origin_tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
