"""Per-workspace alert thresholds and notification choices.

Phase one kept the thresholds as code constants. They are still the defaults, and a workspace that
never opens the settings dialog gets exactly phase one's behaviour; ``staffos_ops_settings`` only
holds what somebody changed. These are product settings an administrator sets on the page, not
deployment switches -- the deployment still has one master switch, ``ENTERPRISE_MODE``.

Every threshold has a range. A failure rate of 0 % or a "stuck" floor of one minute would turn the
page into noise, and the email notifications with it.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now

from .models import OpsSettings

SEVERITIES = ("critical", "warning", "info")


class Thresholds(BaseModel):
    """What each rule in ``staffos.ops.alerts`` fires on. Field names are the API's."""

    model_config = ConfigDict(extra="forbid")

    #: Failure spike: at least this many failures in the last two hours, at least this share of runs.
    failure_min: int = Field(default=10, ge=1, le=100_000)
    failure_rate: float = Field(default=0.2, ge=0.01, le=1.0)
    #: Latency regression: P95 of the last two hours at least this many times the 7-day P95.
    latency_factor: float = Field(default=2.0, ge=1.1, le=50.0)
    latency_min_runs: int = Field(default=20, ge=1, le=100_000)
    #: Stuck run: running for this long *and* this many times its app's usual P95.
    stuck_minutes: int = Field(default=30, ge=5, le=7 * 24 * 60)
    stuck_factor: float = Field(default=2.0, ge=1.0, le=50.0)
    #: A form waiting on a person for this long.
    human_input_wait_minutes: int = Field(default=120, ge=5, le=30 * 24 * 60)
    #: Tasks waiting in any watched queue.
    queue_backlog: int = Field(default=100, ge=1, le=10_000_000)
    #: The oldest queued managed turn waiting this long.
    turn_wait_minutes: int = Field(default=5, ge=1, le=24 * 60)


DEFAULT_THRESHOLDS = Thresholds()


class Notification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    #: Alerts at least this severe are mailed.
    min_severity: str = Field(default="critical", pattern="^(critical|warning|info)$")
    #: Account ids; ``None`` means every owner and admin of the workspace.
    recipients: list[str] | None = None


def _row(session: Session, tenant_id: str) -> OpsSettings | None:
    return session.scalar(sa.select(OpsSettings).where(OpsSettings.tenant_id == tenant_id))


def thresholds_of(stored: dict[str, Any] | None) -> Thresholds:
    """Stored overrides on top of the defaults. A value that no longer validates -- a range
    tightened after it was saved -- falls back to its default instead of breaking the page."""
    merged = DEFAULT_THRESHOLDS.model_dump()
    for key, value in (stored or {}).items():
        if key not in merged:
            continue
        try:
            Thresholds.model_validate({**merged, key: value})
        except ValidationError:
            continue
        merged[key] = value
    return Thresholds.model_validate(merged)


def load(session: Session, tenant_id: str) -> tuple[Thresholds, Notification]:
    row = _row(session, tenant_id)
    if row is None:
        return DEFAULT_THRESHOLDS, Notification()
    notification = Notification(
        enabled=bool(row.notify_enabled),
        min_severity=row.notify_min_severity if row.notify_min_severity in SEVERITIES else "critical",
        recipients=list(row.notify_recipients) if row.notify_recipients is not None else None,
    )
    return thresholds_of(row.thresholds), notification


def save(
    session: Session,
    tenant_id: str,
    *,
    thresholds: Thresholds,
    notification: Notification,
    account_id: str,
) -> None:
    """Store only the thresholds that differ from the defaults, so changing a default later
    reaches every workspace that never touched that value."""
    changed = {
        key: value for key, value in thresholds.model_dump().items() if value != getattr(DEFAULT_THRESHOLDS, key)
    }
    row = _row(session, tenant_id)
    if row is None:
        row = OpsSettings(tenant_id=tenant_id)
        session.add(row)
    row.thresholds = changed or None
    row.notify_enabled = notification.enabled
    row.notify_min_severity = notification.min_severity
    row.notify_recipients = notification.recipients
    row.updated_by = account_id
    row.updated_at = naive_utc_now()
