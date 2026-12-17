"""The daily retention pass over local Agent traces.

Scheduled by ``extensions/ext_staffos.py`` on the ``retention`` queue, beside upstream's own log
cleanups. Upstream's collection inbox has a purge of its own (``reconcile_application_traces``,
``OPS_AGENT_TRACE_RETENTION_DAYS``); this one never touches it.
"""

from __future__ import annotations

import logging

from celery import shared_task

from configs import dify_config
from core.db.session_factory import get_session_maker

from . import store

logger = logging.getLogger(__name__)


@shared_task(queue="retention", ignore_result=True)
def purge_agent_traces_task() -> None:
    removed, stripped = store.purge(
        get_session_maker(),
        retention_days=dify_config.STAFFOS_AGENT_TRACE_RETENTION_DAYS,
        content_retention_days=dify_config.STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS,
    )
    logger.info("staffos agent traces: removed %s, stripped content from %s", removed, stripped)
