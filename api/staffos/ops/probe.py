"""Health of the components a run depends on, probed in parallel at request time.

Each probe answers the same shape -- status, how long it took, a short detail -- so the page
renders one row per component without knowing what a component is. Statuses:

``ok``       answered, quickly
``slow``     answered, but slower than ``SLOW_MS``
``down``     did not answer, or answered with a server error
``unknown``  nothing to ask: the component is not configured here, or has not reported yet

HTTP probes count any response below 500 as alive. Several of these services have no health
route (the agent backend answers 404 at its root), and "the process is up and serving HTTP" is
the question being asked; whether a given call through it works is what the run statistics show.

Every probe has its own timeout, and the whole batch runs concurrently, so one hung component
costs ``TIMEOUT_S`` once rather than once per component.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import httpx
import sqlalchemy as sa

from configs import dify_config
from extensions.ext_database import db
from extensions.ext_redis import redis_client

from .tasks import HEARTBEAT_KEY

logger = logging.getLogger(__name__)

TIMEOUT_S = 1.0
SLOW_MS = 500
#: The five-minute rollup writes the heartbeat. Two missed ticks is slow, six is down.
HEARTBEAT_SLOW_S = 10 * 60
HEARTBEAT_DOWN_S = 30 * 60


def _result(component: str, status: str, latency_ms: int | None = None, detail: str = "") -> dict[str, Any]:
    return {"component": component, "status": status, "latency_ms": latency_ms, "detail": detail}


def _timed(component: str, check: Callable[[], str | None]) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        detail = check() or ""
    except Exception as exc:
        latency = int((time.perf_counter() - started) * 1000)
        return _result(component, "down", latency, type(exc).__name__)
    latency = int((time.perf_counter() - started) * 1000)
    return _result(component, "slow" if latency >= SLOW_MS else "ok", latency, detail)


def _http(component: str, base_url: str | None, path: str) -> Callable[[], dict[str, Any]]:
    def probe() -> dict[str, Any]:
        if not base_url:
            return _result(component, "unknown", detail="not_configured")

        def check() -> str:
            response = httpx.get(f"{str(base_url).rstrip('/')}{path}", timeout=TIMEOUT_S)
            if response.status_code >= 500:
                raise RuntimeError(f"HTTP {response.status_code}")
            return ""

        return _timed(component, check)

    return probe


def _database() -> dict[str, Any]:
    def check() -> None:
        with db.engine.connect() as connection:
            connection.execute(sa.text("SELECT 1"))

    return _timed("database", check)


def _redis() -> dict[str, Any]:
    return _timed("redis", lambda: None if redis_client.ping() else "")


def _worker(now: datetime) -> dict[str, Any]:
    """Beat and the worker, judged by the last rollup that finished.

    The cheap and honest signal: ``celery inspect ping`` takes seconds and only says a worker
    answered, while a fresh heartbeat says beat scheduled the task *and* a worker consuming the
    queue ran it to the end.
    """
    try:
        raw = redis_client.get(HEARTBEAT_KEY)
    except Exception as exc:
        return _result("worker", "down", detail=type(exc).__name__)
    if not raw:
        return _result("worker", "unknown", detail="no_heartbeat")
    value = raw.decode() if isinstance(raw, bytes) else str(raw)
    try:
        age = (now - datetime.fromisoformat(value)).total_seconds()
    except ValueError:
        return _result("worker", "unknown", detail="no_heartbeat")
    status = "ok" if age < HEARTBEAT_SLOW_S else "slow" if age < HEARTBEAT_DOWN_S else "down"
    return {**_result("worker", status), "age_s": int(max(age, 0))}


def probe_all(now: datetime) -> list[dict[str, Any]]:
    probes: list[Callable[[], dict[str, Any]]] = [
        _database,
        _redis,
        lambda: _worker(now),
        _http("plugin_daemon", str(dify_config.PLUGIN_DAEMON_URL), "/health/check"),
        _http("code_sandbox", str(dify_config.CODE_EXECUTION_ENDPOINT), "/health"),
        _http("agent_backend", dify_config.AGENT_BACKEND_BASE_URL, "/"),
    ]
    results: list[dict[str, Any]] = [_result("api", "ok", 0)]
    # Probes that touch the database or Redis need the app context the request already has.
    app = _current_app_or_none()

    def run(probe: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        if app is None:
            return probe()
        with app.app_context():
            return probe()

    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        results.extend(pool.map(run, probes))
    return results


def _current_app_or_none():
    try:
        from flask import current_app

        return current_app._get_current_object()  # type: ignore[attr-defined]
    except RuntimeError:
        return None
