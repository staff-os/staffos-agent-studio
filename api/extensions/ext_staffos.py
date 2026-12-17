"""Entry point of the StaffOS enterprise layer.

This is the *only* place enterprise code is wired into the application. Adding a new enterprise
capability means adding a registration here, never an edit inside an upstream module -- which is
what keeps ``docs/staffos/injection-points.md`` short.

Independent switches, all off by default, so an unconfigured deployment and every upstream
test behave exactly as if this file did not exist:

  STAFFOS_EXTENSION_ENABLED             hooks and the enterprise API blueprint
  STAFFOS_PLATFORM_ENABLED           sign-in and agent authorization through the portal-access gateway
  STAFFOS_DATA_SCOPING_ENABLED          members see only the apps and agents they own
  STAFFOS_PLUGIN_PERMISSION_HARDENED    plugin installs default to owners and admins
  STAFFOS_AUDIT_LOG_ENABLED             who changed what, sign-ins, web app refusals, kept on record
  STAFFOS_TELEMETRY_EXPORT_ENABLED      upstream's enterprise OTLP telemetry, to the customer's collector
  STAFFOS_AGENT_LIMITS_ENABLED          per-Agent run limits and the repeated-tool-call guard

None of them is nested inside another, and each split has the same reason: a switch that reads
as on while its wiring never ran is a failure nobody can debug from the symptom.
``SystemFeatureService`` advertises the SSO button off ``STAFFOS_PLATFORM_ENABLED`` alone, so
nesting it would show a sign-in button whose endpoint was never registered; nesting data scoping
would let a deployment write it down, restart, and get no scoping at all because the extension
layer happened to be off.

STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED is the exception, and nests inside portal-access on purpose: it
holds web apps to the portal session portal-access provides and has nothing to hold them to without
it. Whether it took effect shows where it is looked for -- the start-up log line, and
``webapp_access_control`` in the console's portal-access status, which is a 404 while portal-access
is off.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from configs import dify_config

# Unconditional, and it has to stay that way: this is what puts the Managed Agents tables into
# ``Base.metadata``. Schema does not follow a feature switch -- a table that is only declared
# when a flag is on makes ``alembic autogenerate`` want to drop it the next time someone runs it
# from a deployment where the flag is off. STAFFOS_MANAGED_AGENTS_ENABLED gates the endpoints,
# never the tables. See staffos/managed/models.py.
from staffos import managed as _managed  # noqa: F401
from staffos.audit import models as _audit_models  # noqa: F401  -- same, for the audit log
from staffos.invocations import models as _invocation_models  # noqa: F401  -- same, for the invocation log
from staffos.migration import models as _migration_models  # noqa: F401  -- same, for resource migration
from staffos.ops import models as _ops_models  # noqa: F401  -- same, for the operations overview
from staffos.portal_access import models as _portal_access_models  # noqa: F401  -- same, for agent grants
from staffos.quality import models as _quality_models  # noqa: F401  -- same, for agent quality
from staffos.skill_market import models as _skill_market_models  # noqa: F401  -- same, for the skill market
from staffos.traces import models as _trace_models  # noqa: F401  -- same, for local agent traces

if TYPE_CHECKING:
    from dify_app import DifyApp

logger = logging.getLogger(__name__)


def is_enabled() -> bool:
    """Whether ``app_factory`` should call ``init_app`` at all.

    True when any of the switches is on, not only the extension layer: ``app_factory`` skips an
    extension whose ``is_enabled`` is false, so tying this to STAFFOS_EXTENSION_ENABLED alone
    would silently drop portal-access, data scoping and the hardening whenever the layer is off --
    the very nesting the module docstring rules out.
    """
    return bool(
        dify_config.STAFFOS_EXTENSION_ENABLED
        or dify_config.STAFFOS_PLATFORM_ENABLED
        or dify_config.STAFFOS_DATA_SCOPING_ENABLED
        or dify_config.STAFFOS_PLUGIN_PERMISSION_HARDENED
        or dify_config.STAFFOS_AUDIT_LOG_ENABLED
        or dify_config.STAFFOS_TELEMETRY_EXPORT_ENABLED
        or dify_config.STAFFOS_AGENT_LIMITS_ENABLED
    )


def _extension_layer_enabled() -> bool:
    return bool(dify_config.STAFFOS_EXTENSION_ENABLED)


def init_app(app: DifyApp) -> None:
    _register_data_scoping()

    if _extension_layer_enabled():
        _register_agent_traces(app)
        _register_hooks()
        _register_blueprint(app)
        _register_console_blueprint(app)
        _register_managed_agents(app)
        _register_resource_migration()
        _register_ops_overview(app)

    _register_agent_limits()
    _register_portal_access(app)
    _register_staffos(app)
    _register_plugin_permission_hardening(app)
    _register_audit_log(app)
    _register_telemetry_export(app)


def _register_agent_traces(app: DifyApp) -> None:
    """Keep every collected run's execution tree here -- Agent runs, and the workflow runs and chat,
    agent-chat and completion messages of apps with no external tracing -- with seven hooks and a
    daily purge.

    The hooks go in whatever STAFFOS_AGENT_TRACE_ENABLED says -- runs frozen for the local store
    while it was on still have to be finished and hidden after it is turned off, and
    ``staffos.traces.collection`` explains why only the hooks that start collecting read it. Called
    before ``_register_hooks`` so its start-up line lists them.

    Collection itself is upstream's and has switches of its own, on both sides of the wire: the
    api's OPS_AGENT_TRACE_ENABLED and the agent backend's DIFY_AGENT_APPLICATION_TRACING_ENABLED.
    The first is checked here, because with it off "on" collects nothing and nothing says so.
    """
    from staffos.traces import collection
    from staffos.traces import tasks as _trace_tasks  # noqa: F401  -- importing registers the purge

    collection.register()
    if not dify_config.STAFFOS_AGENT_TRACE_ENABLED:
        return
    celery_app = app.extensions.get("celery")
    if celery_app is not None and (
        dify_config.STAFFOS_AGENT_TRACE_RETENTION_DAYS > 0 or dify_config.STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS > 0
    ):
        from celery.schedules import crontab

        celery_app.conf.beat_schedule["staffos_agent_trace_purge"] = {
            "task": "staffos.traces.tasks.purge_agent_traces_task",
            "schedule": crontab(minute="50", hour="4"),
        }
    if not dify_config.OPS_AGENT_TRACE_ENABLED:
        logger.warning("staffos agent traces on, but OPS_AGENT_TRACE_ENABLED is off: nothing is collected")
        return
    logger.info(
        "staffos agent traces enabled: content %s",
        "kept on every run" if dify_config.STAFFOS_AGENT_TRACE_CAPTURE_CONTENT else "kept only in content windows",
    )


def _register_agent_limits() -> None:
    """Carry per-Agent run limits and the repeated-tool-call guard to every Agent run request.

    Outside the extension layer, like data scoping, and for the same reason: limits are applied in
    whichever process builds a run request -- the API for Agent App turns, the workers for workflow
    Agent nodes, Managed Agents turns and evaluation attempts -- and a switch that reads as on must
    not depend on another one for its wiring. The filter re-reads STAFFOS_AGENT_LIMITS_ENABLED on
    every call; registering it while the switch is off costs one comparison per request.

    The limits themselves are edited on the enterprise console blueprint, so changing them needs the
    extension layer; applying stored ones does not. The agent backend must be the enterprise build:
    an upstream agent backend rejects the staffos_limits layer and every Agent run with it.
    """
    from staffos.quality import limits

    limits.register()
    if dify_config.STAFFOS_AGENT_LIMITS_ENABLED:
        logger.info(
            "staffos agent limits enabled: at most %s model requests a turn, loop guard warns at %s and stops at %s",
            min(dify_config.STAFFOS_AGENT_MAX_STEPS_CAP, limits.RUNTIME_MAX_STEPS),
            dify_config.STAFFOS_AGENT_LOOP_WARN_THRESHOLD,
            dify_config.STAFFOS_AGENT_LOOP_STOP_THRESHOLD,
        )


def _register_telemetry_export(app: DifyApp) -> None:
    """Upstream's enterprise telemetry, out to the collector in ENTERPRISE_OTLP_ENDPOINT.

    Off the edition gate that keeps it Enterprise-only; ``staffos.telemetry_export`` says how and
    why no upstream file is touched for it. Runs in the api and in every worker, which is where
    the runs it reports happen.
    """
    if not dify_config.STAFFOS_TELEMETRY_EXPORT_ENABLED:
        return

    from staffos import telemetry_export

    if not dify_config.ENTERPRISE_OTLP_ENDPOINT.strip():
        logger.info("staffos telemetry export on, but ENTERPRISE_OTLP_ENDPOINT is empty: nothing is sent")
        return
    if telemetry_export.enable(app):
        logger.info(
            "staffos telemetry export enabled: %s over %s, content %s",
            dify_config.ENTERPRISE_OTLP_ENDPOINT,
            dify_config.ENTERPRISE_OTLP_PROTOCOL,
            "included" if dify_config.ENTERPRISE_INCLUDE_CONTENT else "left out",
        )


def _register_audit_log(app: DifyApp) -> None:
    """Write down what happens: an ``after_request`` hook, and a daily purge past retention.

    The hook sits on the application, not on a blueprint, because two of the things it records
    happen off the console: the portal-access sign-in on ``staffos_sso`` and the web app refusals
    on upstream's ``web``. It records only what ``staffos.audit.recorder`` picks out.

    The purge goes on the ``retention`` queue beside upstream's own log cleanups, appended to
    the beat schedule the way Managed Agents appends its sweep (``ext_celery`` is initialised
    first). The query endpoints are on the enterprise console blueprint and come with it.
    """
    if not dify_config.STAFFOS_AUDIT_LOG_ENABLED:
        return

    from staffos.audit import recorder
    from staffos.audit import tasks as _audit_tasks  # noqa: F401  -- importing registers the purge

    app.before_request(recorder.before_request)
    app.after_request(recorder.after_request)
    celery_app = app.extensions.get("celery")
    if celery_app is not None and dify_config.STAFFOS_AUDIT_LOG_RETENTION_DAYS > 0:
        from celery.schedules import crontab

        celery_app.conf.beat_schedule["staffos_audit_log_purge"] = {
            "task": "staffos.audit.tasks.purge_audit_logs_task",
            "schedule": crontab(minute="30", hour="4"),
        }
    logger.info(
        "staffos audit log enabled: kept %s",
        f"{dify_config.STAFFOS_AUDIT_LOG_RETENTION_DAYS} days"
        if dify_config.STAFFOS_AUDIT_LOG_RETENTION_DAYS
        else "for good",
    )


def _register_plugin_permission_hardening(app: DifyApp) -> None:
    """Give a workspace with no plugin permissions the enterprise default on its first plugin call.

    Registered after the portal-access guard, so a request the guard turns away never reaches it.
    See ``staffos.hardening.plugin_permission`` for why this is a ``before_request`` and not an
    edit to upstream's decorator.
    """
    if not dify_config.STAFFOS_PLUGIN_PERMISSION_HARDENED:
        return

    from staffos.hardening import plugin_permission

    app.before_request(plugin_permission.before_request)
    logger.info(
        "staffos plugin permissions hardened: a workspace without a choice gets installs by %s, debugging by %s",
        plugin_permission.ENTERPRISE_INSTALL_PERMISSION.value,
        plugin_permission.ENTERPRISE_DEBUG_PERMISSION.value,
    )


def _register_data_scoping() -> None:
    """Attach ownership scoping to the app and agent read paths.

    Runs before _register_hooks so the log line there reports these handlers too. The handlers
    re-read the switch on every call, so importing this module can never be what turns scoping
    on -- see ``staffos.scoping.visibility.scoped_account_id``.
    """
    if not dify_config.STAFFOS_DATA_SCOPING_ENABLED:
        return

    from staffos import scoping  # noqa: F401  -- importing registers the handlers

    logger.info("staffos data scoping enabled: members see only the apps and agents they own")


def _register_hooks() -> None:
    """Import the modules that attach handlers to the hook registry.

    Registration happens as an import side effect of the ``@hooks.on`` / ``@hooks.filter_``
    decorators, so listing a module here is all that is required.
    """
    from staffos import hooks

    registered = hooks.registered()
    if registered["listeners"] or registered["filters"]:
        logger.info("staffos hooks registered: %s", registered)


def _register_managed_agents(app: DifyApp) -> None:
    """Import the Managed Agents Celery tasks, and schedule the turn-recovery sweep.

    Registration is an import side effect of ``@shared_task``, and this import has to happen
    after the app exists rather than at module import time: the task module reaches the turn
    runner, which reaches the Agent App request builder and most of ``core``. Pulling that in
    while extensions are still loading would invert the import order the rest of the layer
    depends on.

    Imported in the API process too, not just the worker: that is what makes ``dispatch_turn``
    able to name the task when it queues one.

    The beat entry is appended to the Celery app rather than added to ``ext_celery.py``, which
    is what keeps this an enterprise capability with no injection point of its own. It works
    because ``ext_celery`` initialises before this extension -- see ``app_factory.py``, where
    ``ext_staffos`` is deliberately last -- so ``conf.beat_schedule`` already exists by now.
    """
    if not dify_config.STAFFOS_MANAGED_AGENTS_ENABLED:
        return

    from staffos.managed import tasks  # noqa: F401  -- importing registers the Celery tasks

    celery_app = app.extensions.get("celery")
    if celery_app is None:
        # Only reachable if the extension order changes. Turns still run; what is lost is the
        # recovery of ones whose worker died, so this has to be loud rather than silent.
        logger.error("staffos managed agents: celery is not initialised, the stale-turn sweep is not scheduled")
        return

    from datetime import timedelta

    celery_app.conf.beat_schedule["staffos_managed_turn_sweep"] = {
        "task": "staffos.managed.tasks.sweep_managed_turns_task",
        "schedule": timedelta(minutes=dify_config.STAFFOS_MANAGED_TURN_SWEEP_INTERVAL_MINUTES),
    }
    # The cron triggers. Its own entry rather than work folded into the sweep: the two answer to
    # different intervals -- recovery can be minutes late without anyone noticing, a schedule
    # written as "every minute" cannot -- and a tick that fails should not take the other with it.
    celery_app.conf.beat_schedule["staffos_managed_trigger_poll"] = {
        "task": "staffos.managed.tasks.poll_managed_triggers_task",
        "schedule": timedelta(minutes=dify_config.STAFFOS_MANAGED_TRIGGER_POLL_INTERVAL_MINUTES),
    }
    logger.info(
        "staffos managed agents enabled: turns run on queue %s, stale turns swept every %s minutes, "
        "cron triggers polled every %s minutes",
        dify_config.STAFFOS_MANAGED_TURN_QUEUE,
        dify_config.STAFFOS_MANAGED_TURN_SWEEP_INTERVAL_MINUTES,
        dify_config.STAFFOS_MANAGED_TRIGGER_POLL_INTERVAL_MINUTES,
    )


def _register_resource_migration() -> None:
    """Import the resource migration Celery task, so the API can queue it and the worker run it.

    Gated with the rest of the extension layer, because the endpoints that queue it are on the
    enterprise console blueprint. Unlike Managed Agents there is no switch of its own and no beat
    entry: a migration only ever runs because somebody asked for one.
    """
    from staffos.migration import tasks  # noqa: F401  -- importing registers the Celery task


def _register_ops_overview(app: DifyApp) -> None:
    """Import the operations-overview tasks, put them on beat, and listen for run starts.

    Gated with the rest of the extension layer, like resource migration: the endpoints that read
    what these tasks write are on the enterprise console blueprint, and without them the table
    would be kept current for nobody. Beat entries are appended here for the reason
    ``_register_managed_agents`` gives -- it keeps ``ext_celery.py`` out of the injection ledger.

    Every five minutes for the last two hours, and nightly for the whole previous day; see
    ``staffos/ops/tasks.py`` for why both. The nightly run is at 02:30 UTC, clear of upstream's
    02:00 and 03:00 cleanup jobs. Alerts are evaluated (and mailed) every two minutes.

    ``workflow.run_started`` is emitted by upstream's persistence layer (injection point 184) in
    whichever process runs the workflow, so the listener is registered here, in every process.
    """
    from staffos import hooks
    from staffos.ops import tasks  # noqa: F401  -- importing registers the Celery tasks
    from staffos.ops.stop import remember_task

    hooks.on("workflow.run_started")(remember_task)

    celery_app = app.extensions.get("celery")
    if celery_app is None:
        logger.error("staffos ops overview: celery is not initialised, run statistics will not be rolled up")
        return

    from datetime import timedelta

    from celery.schedules import crontab

    celery_app.conf.beat_schedule["staffos_ops_rollup_recent"] = {
        "task": "staffos.ops.tasks.rollup_recent_ops_stats_task",
        "schedule": timedelta(minutes=5),
    }
    celery_app.conf.beat_schedule["staffos_ops_rollup_previous_day"] = {
        "task": "staffos.ops.tasks.rollup_previous_day_ops_stats_task",
        "schedule": crontab(minute="30", hour="2"),
    }
    celery_app.conf.beat_schedule["staffos_ops_alerts_sync"] = {
        "task": "staffos.ops.tasks.sync_ops_alerts_task",
        "schedule": timedelta(minutes=2),
    }


def _register_blueprint(app: DifyApp) -> None:
    from controllers.staffos import bp as staffos_bp

    app.register_blueprint(staffos_bp)
    logger.info("staffos blueprint registered at %s", dify_config.STAFFOS_API_URL_PREFIX)


def _register_console_blueprint(app: DifyApp) -> None:
    """Mount the enterprise console endpoints under /console/api/staffos.

    Separate from `_register_blueprint` because it answers to a different constraint: that
    blueprint is deliberately off upstream's prefixes, this one is deliberately on the console
    prefix so the frontend reaches it with its existing client. See `controllers/staffos/console_api`.

    CORS is copied from the SSO blueprint below for the same reason it is copied there: these paths
    sit under /console/api and the frontend calls them with credentials, so anything looser breaks
    the request and anything tighter is inconsistent with the endpoints on either side of it.

    Gated on STAFFOS_EXTENSION_ENABLED with the rest of the layer. A deployment that turns the
    layer off serves 404 here, which is what the frontend's empty-state path already handles.
    """
    from controllers.staffos.console_api import bp as staffos_console_bp
    from extensions.ext_blueprints import AUTHENTICATED_HEADERS, EXPOSED_HEADERS, _apply_cors_once

    _apply_cors_once(
        staffos_console_bp,
        resources={r"/*": {"origins": dify_config.CONSOLE_CORS_ALLOW_ORIGINS}},
        supports_credentials=True,
        allow_headers=list(AUTHENTICATED_HEADERS),
        methods=["GET", "POST", "DELETE", "OPTIONS"],
        expose_headers=list(EXPOSED_HEADERS),
    )
    app.register_blueprint(staffos_console_bp)
    logger.info("staffos console blueprint registered at %s", staffos_console_bp.url_prefix)


def _register_portal_access(app: DifyApp) -> None:
    """Sign-in and agent authorization through the portal-access gateway.

    Gated on STAFFOS_PLATFORM_ENABLED alone. Four pieces, all or none:

    * ``staffos_sso`` -- the sign-in bridge on the fixed paths upstream's sign-in page calls;
    * ``staffos_portal_access`` -- identity, directory and grant endpoints for the console;
    * the guard, before every console request;
    * the list, lookup and permission-key filters on upstream's hook points.

    Refuses to start alongside RBAC_ENABLED: with RBAC on, upstream asks the enterprise RBAC
    service about every agent action, and two authorities answering the same question is a
    deployment nobody can reason about.

    CORS is copied from upstream's console blueprint: these paths sit under /console/api and the
    frontend calls them with credentials, so anything looser breaks the request and anything
    tighter is inconsistent with the endpoints on either side.
    """
    from staffos import portal_access

    if not portal_access.enabled():
        return
    if dify_config.RBAC_ENABLED:
        raise RuntimeError("STAFFOS_PLATFORM_ENABLED requires RBAC_ENABLED=false")

    from controllers.staffos.portal_access_api import bp as portal_access_bp
    from controllers.staffos_sso import bp as staffos_sso_bp
    from extensions.ext_blueprints import AUTHENTICATED_HEADERS, EXPOSED_HEADERS, _apply_cors_once
    from staffos.portal_access import filters as _filters  # noqa: F401  -- importing registers the handlers
    from staffos.portal_access.guard import before_request

    for blueprint, methods in (
        (staffos_sso_bp, ["GET", "OPTIONS"]),
        (portal_access_bp, ["GET", "PUT", "POST", "OPTIONS"]),
    ):
        _apply_cors_once(
            blueprint,
            resources={r"/*": {"origins": dify_config.CONSOLE_CORS_ALLOW_ORIGINS}},
            supports_credentials=True,
            allow_headers=list(AUTHENTICATED_HEADERS),
            methods=methods,
            expose_headers=list(EXPOSED_HEADERS),
        )
        app.register_blueprint(blueprint)
    app.before_request(before_request)
    logger.info(
        "staffos portal integration (%s) enabled: gateway %s, grants at %s",
        portal_access.provider(),
        portal_access.gateway_url(),
        portal_access_bp.url_prefix,
    )
    _register_webapp_access_control(app)


def _register_staffos(app: DifyApp) -> None:
    """Expose StaffOS ``/.well-known/staffos-manifest.yaml`` and optional Nacos registration.

    Only active when ``STAFFOS_PLATFORM_ENABLED`` is true. The manifest blueprint requires no
    authentication so StaffOS ``platform-iam`` (``NacosProductDiscoveryService``) can pull it
    directly over the internal ``platform_net`` Docker network.
    """
    if not dify_config.STAFFOS_PLATFORM_ENABLED:
        return

    from staffos.platform.manifest import MANIFEST_PATH, staffos_manifest_bp

    app.register_blueprint(staffos_manifest_bp)
    logger.info("staffos staffos manifest endpoint registered at %s", MANIFEST_PATH)

    if dify_config.STAFFOS_PLATFORM_NACOS_ENABLED and not app.testing:
        import sys

        # Skip registering from one-off Flask CLI / Celery worker / migration commands.
        argv0 = (sys.argv[0] if sys.argv else "").lower()
        is_worker_or_cli = any(token in argv0 for token in ("celery", "pytest", "alembic")) or (
            len(sys.argv) > 1 and sys.argv[1] in {"db", "upgrade-db", "create-tenant"}
        )
        if not is_worker_or_cli:
            from staffos.platform.nacos import start_nacos_registration

            start_nacos_registration()


def _register_webapp_access_control(app: DifyApp) -> None:
    """Hold published web apps to the portal session. Part of portal-access: that is where the
    identity comes from, so STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED without it does nothing.

    A ``before_request`` on upstream's ``web`` blueprint, answering with the codes upstream's web
    app already handles; see ``staffos.portal_access.webapp``.
    """
    if not dify_config.STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED:
        return

    from staffos.portal_access import webapp

    app.before_request(webapp.before_request)
    logger.info(
        "staffos web app access control enabled: an App nobody has set is open to %s",
        webapp.DEFAULT_WEBAPP_ACCESS_MODE.value,
    )
