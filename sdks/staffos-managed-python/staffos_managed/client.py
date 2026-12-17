"""A thin client for the StaffOS Managed Agents API.

Thin is the whole design. This is a transport and a cursor, not a framework: it speaks the HTTP
the server already documents, and every method returns the server's JSON unchanged. A session,
an event and a trigger are dicts here because they are dicts on the wire, and a layer of
generated model classes would mean a field the server adds is a field this hides until somebody
regenerates it.

**No dependencies.** The standard library can do everything this needs, including reading a
Server-Sent Events stream, and an SDK that drags in an HTTP library is an SDK that can conflict
with the one the caller already chose.

**Resuming is the interesting part.** Every event carries a ``seq`` that is dense and total
within one session, so following a session is: stream, remember the last ``seq``, and on any
interruption reconnect with that number. ``follow`` does exactly that, which is why it is the
only method here with more than a request in it.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

__all__ = ["ManagedAgentsClient", "ManagedAgentsError"]

DEFAULT_TIMEOUT = 30.0


class ManagedAgentsError(RuntimeError):
    """A non-2xx response.

    ``reason`` is the server's stable machine-readable string -- branch on that, never on
    ``message``, which is written for people and is free to change.
    """

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(f"{status} {reason}: {message}")
        self.status = status
        self.reason = reason
        self.message = message


class ManagedAgentsClient:
    """Sessions, environments and triggers, authenticated with a workspace token.

    ``base_url`` is the deployment's managed API root, normally
    ``https://<host>/staffos/api/v1/managed``.
    """

    def __init__(self, base_url: str, token: str, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # ----------------------------------------------------------- transport

    def _request(self, method: str, path: str, *, body: Any = None, params: dict | None = None) -> Any:
        url = f"{self.base_url}{path}"
        if params:
            # Dropping None rather than sending "None": a parameter the caller did not set
            # should be absent, not present with a string that happens to look like a value.
            cleaned = {key: value for key, value in params.items() if value is not None}
            if cleaned:
                url = f"{url}?{urllib.parse.urlencode(cleaned)}"

        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", f"Bearer {self.token}")
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise _error_from(exc) from None
        return json.loads(payload) if payload else None

    # ------------------------------------------------------------ sessions

    def create_session(
        self,
        agent_id: str,
        *,
        message: str | None = None,
        environment_id: str | None = None,
        title: str | None = None,
        metadata: dict | None = None,
        budget: dict | None = None,
        initial_events: list[dict] | None = None,
    ) -> dict:
        """Create a session, optionally starting it in the same call.

        ``message`` is the common case spelled out: it becomes one ``user.message`` event. Pass
        ``initial_events`` instead when you need the full event vocabulary.
        """
        if message is not None and initial_events is not None:
            raise ValueError("pass message or initial_events, not both")
        if message is not None:
            initial_events = [{"type": "user.message", "content": [{"type": "text", "text": message}]}]

        return self._request(
            "POST",
            "/sessions",
            body=_without_none(
                {
                    "agent_id": agent_id,
                    "environment_id": environment_id,
                    "title": title,
                    "metadata": metadata,
                    "budget": budget,
                    "initial_events": initial_events,
                }
            ),
        )

    def get_session(self, session_id: str) -> dict:
        return self._request("GET", f"/sessions/{session_id}")

    def list_sessions(self, *, status: str | None = None, after: str | None = None, limit: int = 20) -> dict:
        return self._request("GET", "/sessions", params={"status": status, "after": after, "limit": limit})

    def update_session(self, session_id: str, **fields: Any) -> dict:
        return self._request("POST", f"/sessions/{session_id}", body=fields)

    def send(self, session_id: str, message: str) -> dict:
        """Send one user message. 409 ``session_busy`` while a turn is already running."""
        return self._request(
            "POST",
            f"/sessions/{session_id}/events",
            body={"events": [{"type": "user.message", "content": [{"type": "text", "text": message}]}]},
        )

    def send_events(self, session_id: str, events: list[dict]) -> dict:
        return self._request("POST", f"/sessions/{session_id}/events", body={"events": events})

    def cancel(self, session_id: str) -> dict:
        return self._request("POST", f"/sessions/{session_id}/cancel")

    def archive(self, session_id: str) -> dict:
        return self._request("POST", f"/sessions/{session_id}/archive")

    # -------------------------------------------------------------- events

    def list_events(self, session_id: str, *, after: int = 0, limit: int = 100) -> dict:
        """One page of history from a cursor. ``after=0`` is the beginning."""
        return self._request("GET", f"/sessions/{session_id}/events", params={"after": after, "limit": limit})

    def replay(self, session_id: str, *, after: int = 0) -> Iterator[dict]:
        """Every event from a cursor to the present, paging as needed.

        Ends when the history does. Use ``follow`` to keep receiving what happens next.
        """
        cursor = after
        while True:
            page = self.list_events(session_id, after=cursor)
            events = page.get("data") or []
            if not events:
                return
            for event in events:
                yield event
                cursor = event["seq"]

    def stream(self, session_id: str, *, after: int = 0) -> Iterator[dict]:
        """One SSE connection, yielding events until the server closes it.

        Raises on a dropped connection rather than hiding it -- see ``follow`` for the loop that
        reconnects, so that a caller who wants the simple thing gets it and a caller who wants
        to know about disconnections still can.
        """
        request = urllib.request.Request(
            f"{self.base_url}/sessions/{session_id}/events/stream?after={after}", method="GET"
        )
        request.add_header("Authorization", f"Bearer {self.token}")
        request.add_header("Accept", "text/event-stream")

        try:
            response = urllib.request.urlopen(request, timeout=None)
        except urllib.error.HTTPError as exc:
            raise _error_from(exc) from None

        with response:
            for line in response:
                decoded = line.decode("utf-8").rstrip("\n")
                # Only the data line matters: the id and event fields repeat what the JSON
                # already carries, and SSE comments (":" keepalives) are not events.
                if decoded.startswith("data:"):
                    yield json.loads(decoded[5:].strip())

    def follow(
        self,
        session_id: str,
        *,
        after: int = 0,
        reconnect_delay: float = 1.0,
        max_reconnects: int = 10,
    ) -> Iterator[dict]:
        """Follow a session across disconnections, never repeating and never skipping.

        The cursor is what makes this safe: after any interruption it reconnects with the last
        ``seq`` it actually yielded, so a connection that dropped mid-turn resumes exactly where
        the caller's own processing got to -- not where the server thought it was.

        Stops when the session reaches a state that produces nothing more.
        """
        cursor = after
        attempts = 0
        while True:
            try:
                for event in self.stream(session_id, after=cursor):
                    attempts = 0
                    cursor = event["seq"]
                    yield event
                    if event["type"] in {"session.status_idle", "session.status_terminated"}:
                        return
            except ManagedAgentsError:
                # An error the server chose to send -- a bad token, a session that is gone --
                # is not something a retry will fix.
                raise
            except Exception:
                attempts += 1
                if attempts > max_reconnects:
                    raise
                time.sleep(reconnect_delay * attempts)

    # -------------------------------------------------------- environments

    def create_environment(self, name: str, *, config: dict | None = None, **fields: Any) -> dict:
        return self._request("POST", "/environments", body=_without_none({"name": name, "config": config, **fields}))

    def get_environment(self, environment_id: str) -> dict:
        return self._request("GET", f"/environments/{environment_id}")

    def list_environments(self, *, after: str | None = None, limit: int = 20) -> dict:
        return self._request("GET", "/environments", params={"after": after, "limit": limit})

    def update_environment(self, environment_id: str, **fields: Any) -> dict:
        return self._request("POST", f"/environments/{environment_id}", body=fields)

    def archive_environment(self, environment_id: str) -> dict:
        return self._request("POST", f"/environments/{environment_id}/archive")

    # ------------------------------------------------------------ triggers

    def create_trigger(self, name: str, agent_id: str, cron_expression: str, events: list[dict], **fields: Any) -> dict:
        return self._request(
            "POST",
            "/triggers",
            body=_without_none(
                {
                    "name": name,
                    "agent_id": agent_id,
                    "cron_expression": cron_expression,
                    "events": events,
                    **fields,
                }
            ),
        )

    def get_trigger(self, trigger_id: str) -> dict:
        return self._request("GET", f"/triggers/{trigger_id}")

    def list_triggers(self, *, after: str | None = None, limit: int = 20) -> dict:
        return self._request("GET", "/triggers", params={"after": after, "limit": limit})

    def update_trigger(self, trigger_id: str, **fields: Any) -> dict:
        return self._request("POST", f"/triggers/{trigger_id}", body=fields)

    def delete_trigger(self, trigger_id: str) -> dict:
        return self._request("DELETE", f"/triggers/{trigger_id}")


def _without_none(fields: dict) -> dict:
    """Omit unset fields rather than sending nulls.

    The server reads an explicit null as "clear this" on some resources, so sending one for a
    field the caller never mentioned would erase it.
    """
    return {key: value for key, value in fields.items() if value is not None}


def _error_from(exc: urllib.error.HTTPError) -> ManagedAgentsError:
    """Turn an HTTP error into the domain one, keeping the server's ``reason`` when it sent one."""
    try:
        body = json.loads(exc.read().decode("utf-8"))
    except Exception:
        body = {}
    return ManagedAgentsError(
        exc.code,
        body.get("reason") or "http_error",
        body.get("message") or exc.reason or "",
    )
