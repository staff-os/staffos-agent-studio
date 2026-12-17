"""The retention purge: the only thing that ever deletes an audit row.

Scheduled daily by ``extensions/ext_staffos.py`` on the ``retention`` queue, beside upstream's own
log cleanups. ``STAFFOS_AUDIT_LOG_RETENTION_DAYS`` of 0 keeps everything.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import sqlalchemy as sa
from celery import shared_task
from sqlalchemy.orm import Session, sessionmaker

from configs import dify_config
from core.db.session_factory import get_session_maker
from libs.datetime_utils import naive_utc_now

from .models import AuditLog

logger = logging.getLogger(__name__)

PURGE_BATCH_SIZE = 5000


def purge(session_factory: sessionmaker[Session], *, before: datetime, batch_size: int = PURGE_BATCH_SIZE) -> int:
    """Delete every row older than ``before``, a batch per transaction. Returns how many."""
    total = 0
    while True:
        with session_factory() as session:
            ids = session.scalars(sa.select(AuditLog.id).where(AuditLog.created_at < before).limit(batch_size)).all()
            if not ids:
                return total
            session.execute(sa.delete(AuditLog).where(AuditLog.id.in_(ids)))
            session.commit()
            total += len(ids)


@shared_task(queue="retention", ignore_result=True)
def purge_audit_logs_task() -> None:
    days = dify_config.STAFFOS_AUDIT_LOG_RETENTION_DAYS
    if days <= 0:
        return
    removed = purge(get_session_maker(), before=naive_utc_now() - timedelta(days=days))
    logger.info("staffos audit log: removed %s records older than %s days", removed, days)
