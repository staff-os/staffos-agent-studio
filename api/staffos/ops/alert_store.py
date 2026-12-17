"""What happens to an alert over time: started, acknowledged, silenced, cleared.

The rules (``staffos.ops.alerts``) say which conditions hold *now*; this module keeps the record.
``sync`` is the only thing that opens and resolves rows, and only the beat task calls it
(``staffos.ops.tasks.sync_ops_alerts_task``), so evaluation and notification happen whether or
not anybody has the page open. The page reads the rows to annotate the live list, and its two
actions -- acknowledge and silence -- write to the open row of a fingerprint, creating it when
the page saw the alert before the task did.

Semantics, in the words the page uses:

* **Started** is when an evaluation first raised the condition (``first_seen_at``).
* **Acknowledged** means somebody said "mine" (``acknowledged_by``). It does not hide the alert;
  it tells the other administrators not to start on it too.
* **Silenced** hides the alert from the list and from notifications until ``silenced_until``. It
  belongs to the condition, not the occurrence: if the condition clears and comes back inside the
  window, the new occurrence is born silenced.
* **Cleared** is the first evaluation that no longer raised it (``resolved_at``). A condition that
  returns afterwards is a new occurrence.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.account import Account

from .models import OpsAlert
from .rollup import epoch

HISTORY_SPAN = timedelta(days=7)
_HISTORY_LIMIT = 200
#: The silence lengths the page offers. Anything else is rejected, so a typo in an API call
#: cannot silence an alert for a year.
SILENCE_CHOICES_MINUTES = (60, 4 * 60, 24 * 60, 7 * 24 * 60)


def _detail(alert: Mapping[str, Any]) -> dict[str, Any]:
    return {"subject": alert.get("subject"), "values": dict(alert.get("values") or {})}


def _open_list(session: Session, tenant_id: str) -> list[OpsAlert]:
    return list(
        session.scalars(
            sa.select(OpsAlert)
            .where(OpsAlert.tenant_id == tenant_id, OpsAlert.resolved_at.is_(None))
            .order_by(OpsAlert.first_seen_at, OpsAlert.created_at)
        ).all()
    )


def open_rows(session: Session, tenant_id: str) -> dict[str, OpsAlert]:
    # Later rows win. There is one per fingerprint, except when the page opened a row for an alert
    # in the same moment the beat task did; ``sync`` folds such a pair together on its next run.
    return {row.fingerprint: row for row in _open_list(session, tenant_id)}


def _fold_duplicates(rows: list[OpsAlert], now: datetime) -> dict[str, OpsAlert]:
    """Keep the newest open row per fingerprint, carrying over what a person did to the others."""
    kept: dict[str, OpsAlert] = {}
    for row in rows:
        earlier = kept.get(row.fingerprint)
        if earlier is not None:
            row.first_seen_at = min(row.first_seen_at, earlier.first_seen_at)
            if row.acknowledged_by is None:
                row.acknowledged_by, row.acknowledged_at = earlier.acknowledged_by, earlier.acknowledged_at
            if row.silenced_until is None:
                row.silenced_until, row.silenced_by = earlier.silenced_until, earlier.silenced_by
            row.notified_at = row.notified_at or earlier.notified_at
            earlier.resolved_at = now
        kept[row.fingerprint] = row
    return kept


def _carried_silence(session: Session, tenant_id: str, fingerprint: str, now: datetime) -> OpsAlert | None:
    return session.scalar(
        sa.select(OpsAlert)
        .where(
            OpsAlert.tenant_id == tenant_id,
            OpsAlert.fingerprint == fingerprint,
            OpsAlert.silenced_until > now,
        )
        .order_by(OpsAlert.silenced_until.desc())
        .limit(1)
    )


def _open(session: Session, tenant_id: str, alert: Mapping[str, Any], now: datetime) -> OpsAlert:
    row = OpsAlert(
        tenant_id=tenant_id,
        fingerprint=alert["fingerprint"],
        kind=alert["kind"],
        severity=alert["severity"],
        detail=_detail(alert),
        first_seen_at=now,
        last_seen_at=now,
    )
    previous = _carried_silence(session, tenant_id, alert["fingerprint"], now)
    if previous is not None:
        row.silenced_until = previous.silenced_until
        row.silenced_by = previous.silenced_by
    session.add(row)
    return row


def sync(session: Session, tenant_id: str, alerts: Iterable[Mapping[str, Any]], now: datetime) -> list[OpsAlert]:
    """Bring the open rows in line with ``alerts``. Returns the occurrences opened by this call."""
    current = {alert["fingerprint"]: alert for alert in alerts}
    existing = _fold_duplicates(_open_list(session, tenant_id), now)
    opened: list[OpsAlert] = []
    for fingerprint, alert in current.items():
        row = existing.get(fingerprint)
        if row is None:
            opened.append(_open(session, tenant_id, alert, now))
            continue
        row.severity = alert["severity"]
        row.detail = _detail(alert)
        row.last_seen_at = now
    for fingerprint, row in existing.items():
        if fingerprint not in current:
            row.resolved_at = now
    session.flush()
    return opened


def ensure_open(session: Session, tenant_id: str, alert: Mapping[str, Any], now: datetime) -> OpsAlert:
    """The open row for an alert the page is acting on, opened now if the task has not yet."""
    row = open_rows(session, tenant_id).get(alert["fingerprint"])
    return row if row is not None else _open(session, tenant_id, alert, now)


def acknowledge(row: OpsAlert, account_id: str, now: datetime) -> None:
    row.acknowledged_by = account_id
    row.acknowledged_at = now


def silence(row: OpsAlert, account_id: str, minutes: int, now: datetime) -> None:
    if minutes not in SILENCE_CHOICES_MINUTES:
        raise ValueError(f"silence must be one of {SILENCE_CHOICES_MINUTES} minutes")
    row.silenced_until = now + timedelta(minutes=minutes)
    row.silenced_by = account_id


def unsilence(session: Session, tenant_id: str, fingerprint: str, now: datetime) -> int:
    """Lift the silence on a condition, including one waiting to be carried to its next occurrence."""
    result = session.execute(
        sa.update(OpsAlert)
        .where(
            OpsAlert.tenant_id == tenant_id,
            OpsAlert.fingerprint == fingerprint,
            OpsAlert.silenced_until > now,
        )
        .values(silenced_until=None, silenced_by=None)
    )
    return int(getattr(result, "rowcount", 0) or 0)


def is_silenced(row: OpsAlert | None, now: datetime) -> bool:
    return bool(row is not None and row.silenced_until is not None and row.silenced_until > now)


def _names(session: Session, account_ids: Iterable[str | None]) -> dict[str, str]:
    ids = sorted({account_id for account_id in account_ids if account_id})
    if not ids:
        return {}
    return {
        str(account_id): name
        for account_id, name in session.execute(sa.select(Account.id, Account.name).where(Account.id.in_(ids))).tuples()
    }


def _person(names: Mapping[str, str], account_id: str | None) -> dict[str, str] | None:
    if not account_id:
        return None
    return {"id": account_id, "name": names.get(account_id, "")}


def state(row: OpsAlert | None, names: Mapping[str, str], now: datetime) -> dict[str, Any]:
    """The part of an alert the store knows, as the API returns it."""
    if row is None:
        return {
            "id": None,
            "first_seen_at": None,
            "acknowledged_by": None,
            "acknowledged_at": None,
            "silenced_until": None,
            "silenced_by": None,
        }
    silenced = is_silenced(row, now)
    return {
        "id": row.id,
        "first_seen_at": epoch(row.first_seen_at),
        "acknowledged_by": _person(names, row.acknowledged_by),
        "acknowledged_at": epoch(row.acknowledged_at) if row.acknowledged_at else None,
        "silenced_until": epoch(row.silenced_until) if silenced and row.silenced_until else None,
        "silenced_by": _person(names, row.silenced_by) if silenced else None,
    }


def annotate(
    session: Session, tenant_id: str, alerts: list[dict[str, Any]], now: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Attach the stored state to each current alert; split off the silenced ones."""
    rows = open_rows(session, tenant_id)
    names = _names(session, [a for row in rows.values() for a in (row.acknowledged_by, row.silenced_by)])
    active: list[dict[str, Any]] = []
    silenced: list[dict[str, Any]] = []
    for alert in alerts:
        row = rows.get(alert["fingerprint"])
        annotated = {**alert, **state(row, names, now)}
        (silenced if is_silenced(row, now) else active).append(annotated)
    return active, silenced


def history(session: Session, tenant_id: str, now: datetime) -> list[dict[str, Any]]:
    """Every occurrence still open or cleared within ``HISTORY_SPAN``, newest first."""
    rows = session.scalars(
        sa.select(OpsAlert)
        .where(
            OpsAlert.tenant_id == tenant_id,
            sa.or_(OpsAlert.resolved_at.is_(None), OpsAlert.resolved_at >= now - HISTORY_SPAN),
        )
        .order_by(OpsAlert.first_seen_at.desc())
        .limit(_HISTORY_LIMIT)
    ).all()
    names = _names(session, [a for row in rows for a in (row.acknowledged_by, row.silenced_by)])
    return [
        {
            "fingerprint": row.fingerprint,
            "kind": row.kind,
            "severity": row.severity,
            "subject": (row.detail or {}).get("subject"),
            "values": (row.detail or {}).get("values") or {},
            "last_seen_at": epoch(row.last_seen_at),
            "resolved_at": epoch(row.resolved_at) if row.resolved_at else None,
            "notified_at": epoch(row.notified_at) if row.notified_at else None,
            **state(row, names, now),
        }
        for row in rows
    ]
