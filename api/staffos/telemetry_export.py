"""Pushing upstream's enterprise telemetry to the customer's own collector.

Upstream ships a complete OpenTelemetry exporter (``enterprise/telemetry``): a trace per workflow
run with a span per node, a structured log per event, and counters and histograms for runs,
tokens, latency and errors, all tied together by trace id. Outside its Enterprise edition one test
switches it off -- ``DEPLOYMENT_EDITION == ENTERPRISE and ENTERPRISE_TELEMETRY_ENABLED`` -- asked in
three places. Flipping the edition is not an option: licence checks and a dozen other
Enterprise-only paths follow it.

So this lifts that one gate from outside, without touching an upstream file:

* The two predicates the runtime asks are replaced on their modules:
  ``enterprise.telemetry.exporter.is_enterprise_telemetry_enabled`` (asked through
  ``core.telemetry.gateway``) and ``extensions.ext_enterprise_telemetry.is_enabled`` (asked by
  ``tasks/ops_trace_task.py``). Every caller imports them at call time, so the replacement is what
  it gets.
* The exporter that ``ext_enterprise_telemetry`` would have built at start-up is built here, with
  its event handlers and its shutdown hook -- that extension ran before this one and skipped.
* The metric and log task is imported into Celery as ``ext_celery`` would have, and sent to the
  ``ops_trace`` queue. Upstream gives it a queue of its own, ``enterprise_telemetry``, which no
  worker here consumes; its events would pile up in Redis unread.

Content -- inputs, outputs, prompts -- stays out unless ENTERPRISE_INCLUDE_CONTENT says otherwise,
which is upstream's default. Nothing is sent, and nothing above happens, while
ENTERPRISE_OTLP_ENDPOINT is empty.
"""

from __future__ import annotations

import atexit
import logging
from typing import TYPE_CHECKING

from configs import dify_config
from enums import DeploymentEdition

if TYPE_CHECKING:
    from dify_app import DifyApp

logger = logging.getLogger(__name__)

QUEUE = "ops_trace"
TASK_MODULE = "tasks.enterprise_telemetry_task"


def wanted() -> bool:
    """Whether this deployment asks for the export: the switch, and somewhere to send it."""
    return bool(dify_config.STAFFOS_TELEMETRY_EXPORT_ENABLED and dify_config.ENTERPRISE_OTLP_ENDPOINT.strip())


def upstream_handles_it() -> bool:
    return bool(
        dify_config.DEPLOYMENT_EDITION == DeploymentEdition.ENTERPRISE and dify_config.ENTERPRISE_TELEMETRY_ENABLED
    )


def _enabled() -> bool:
    return True


def enable(app: DifyApp) -> bool:
    """Lift the edition gate for this process. Returns whether it did."""
    if not wanted() or upstream_handles_it():
        return False

    from enterprise.telemetry import exporter as exporter_module
    from extensions import ext_enterprise_telemetry

    exporter_module.is_enterprise_telemetry_enabled = _enabled
    ext_enterprise_telemetry.is_enabled = _enabled

    if ext_enterprise_telemetry.get_enterprise_exporter() is None:
        exporter = exporter_module.EnterpriseExporter(dify_config)
        ext_enterprise_telemetry._exporter = exporter
        atexit.register(exporter.shutdown)
        # Importing registers the blinker handlers, as ext_enterprise_telemetry.init_app does.
        import enterprise.telemetry.event_handlers  # noqa: F401  # pyright: ignore[reportUnusedImport]

    celery_app = app.extensions.get("celery")
    if celery_app is not None:
        imports = list(celery_app.conf.imports or ())
        if TASK_MODULE not in imports:
            celery_app.conf.imports = [*imports, TASK_MODULE]
        from tasks.enterprise_telemetry_task import process_enterprise_telemetry

        # apply_async reads it on the first send and keeps it; this runs at start-up, before any.
        process_enterprise_telemetry.queue = QUEUE  # type: ignore[attr-defined]
    return True
