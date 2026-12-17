"""The Celery task that runs a queued export or import.

It carries ids only; the task row is the system of record (see ``models``). ``max_retries=0``
because an import is not idempotent -- a retry after a crash halfway would create the first half
a second time. A task that dies is failed by the staleness check in ``service`` instead, and can
be confirmed again from a fresh upload.

``dataset`` rather than a queue of its own: it is in the default worker's queue list on every
edition, so the feature works on a stock deployment without touching ``CELERY_QUEUES``, and like
dataset indexing a migration is long, rare and in nobody's request path.
"""

from __future__ import annotations

from celery import shared_task

MIGRATION_QUEUE = "dataset"


@shared_task(queue=MIGRATION_QUEUE, bind=True, max_retries=0, ignore_result=True)
def run_migration_task(self, *, task_id: str, kind: str) -> None:
    del self
    from .service import MigrationService

    if kind == "export":
        MigrationService.run_export(task_id)
    else:
        MigrationService.run_import(task_id)
