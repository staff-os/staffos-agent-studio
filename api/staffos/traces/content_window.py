"""A time-limited permission to keep one app's trace content, for debugging it.

Without content a trace shows which steps ran, how long each took, the model and the tokens,
and which tool failed -- but not what the agent was told, what it answered, what it passed a tool
or why the tool said no. That is the right default for a deployment holding other people's
conversations, and the wrong one for the hour somebody is chasing a bug in one app.

So content is opened per app and closes by itself: a Redis key with a TTL, no table, nothing to
forget to switch back. Opening and closing are console writes, which the audit log records with
who did it (``staffos.audit.recorder``). Runs that *start* while the window is open keep their
content -- the decision is frozen with the run, like every other part of upstream's collection
policy, so a window closing halfway through a long run does not leave half a trace.

Only apps without an external provider are affected. An app that sends traces out has its own
``capture_content`` setting, and opening content here would also send it to that provider.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from extensions.ext_redis import redis_client

MAX_HOURS = 24
_KEY = "staffos:agent-trace:content-window:{tenant_id}:{app_id}"


@dataclass(frozen=True)
class ContentWindow:
    opened_by: str
    expires_at: datetime


def _key(tenant_id: str, app_id: str) -> str:
    return _KEY.format(tenant_id=tenant_id, app_id=app_id)


def current(tenant_id: str, app_id: str) -> ContentWindow | None:
    raw = redis_client.get(_key(tenant_id, app_id))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return ContentWindow(opened_by=str(data["opened_by"]), expires_at=datetime.fromisoformat(data["expires_at"]))
    except (KeyError, TypeError, ValueError):
        return None


def is_open(tenant_id: str, app_id: str) -> bool:
    window = current(tenant_id, app_id)
    return window is not None and window.expires_at > datetime.now(UTC)


def open_window(tenant_id: str, app_id: str, *, account_id: str, hours: int) -> ContentWindow:
    if not 1 <= hours <= MAX_HOURS:
        raise ValueError(f"hours must be between 1 and {MAX_HOURS}")
    window = ContentWindow(opened_by=account_id, expires_at=datetime.now(UTC) + timedelta(hours=hours))
    redis_client.set(
        _key(tenant_id, app_id),
        json.dumps({"opened_by": window.opened_by, "expires_at": window.expires_at.isoformat()}),
        ex=hours * 3600,
    )
    return window


def close_window(tenant_id: str, app_id: str) -> None:
    redis_client.delete(_key(tenant_id, app_id))
