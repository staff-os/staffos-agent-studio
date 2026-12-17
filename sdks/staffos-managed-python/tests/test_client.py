"""The only part of this client with logic in it: the cursor.

Everything else is a URL and a JSON body, and a test that a POST goes to ``/sessions`` mostly
restates the line above it. What is worth testing is what the cursor is for -- that a stream
interrupted mid-turn resumes from what the *caller* processed, not from what the server last
sent, and that neither repeats nor skips an event across the seam.

Run from this directory:  pytest
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from staffos_managed import ManagedAgentsClient, ManagedAgentsError


def _client(**overrides) -> ManagedAgentsClient:
    return ManagedAgentsClient("https://example.test/staffos/api/v1/managed", "evsk-test", **overrides)


# ------------------------------------------------------------------- replay


def test_replay_pages_until_the_history_runs_out(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    pages = [
        {"data": [{"seq": 1, "type": "user.message"}, {"seq": 2, "type": "agent.message"}]},
        {"data": [{"seq": 3, "type": "session.status_idle"}]},
        {"data": []},
    ]
    asked: list[int] = []

    def fake_list(session_id, *, after=0, limit=100):
        asked.append(after)
        return pages[len(asked) - 1]

    monkeypatch.setattr(client, "list_events", fake_list)

    assert [event["seq"] for event in client.replay("s")] == [1, 2, 3]
    # Each page is asked for from the last seq actually yielded, so nothing is fetched twice.
    assert asked == [0, 2, 3]


def test_replay_starts_where_the_caller_left_off(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    monkeypatch.setattr(client, "list_events", lambda session_id, *, after=0, limit=100: {"data": []})
    assert list(client.replay("s", after=41)) == []


# ------------------------------------------------------------------- follow


def test_follow_stops_when_the_session_goes_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    monkeypatch.setattr(
        client,
        "stream",
        lambda session_id, *, after=0: iter(
            [
                {"seq": 1, "type": "agent.message"},
                {"seq": 2, "type": "session.status_idle"},
                {"seq": 3, "type": "should.never.arrive"},
            ]
        ),
    )
    assert [event["seq"] for event in client.follow("s")] == [1, 2]


def test_follow_resumes_from_what_the_caller_actually_got(monkeypatch: pytest.MonkeyPatch) -> None:
    """The point of the cursor: a connection lost mid-turn must not repeat or skip an event."""
    client = _client()
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    resumed_from: list[int] = []

    def flaky(session_id, *, after=0):
        resumed_from.append(after)
        if len(resumed_from) == 1:
            yield {"seq": 1, "type": "agent.message"}
            yield {"seq": 2, "type": "agent.tool_use"}
            raise ConnectionResetError("the proxy gave up")
        yield {"seq": 3, "type": "session.status_idle"}

    monkeypatch.setattr(client, "stream", flaky)

    assert [event["seq"] for event in client.follow("s")] == [1, 2, 3]
    assert resumed_from == [0, 2]


def test_follow_gives_up_rather_than_reconnecting_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    def always_drops(session_id, *, after=0):
        raise ConnectionResetError("no route")
        yield  # pragma: no cover -- makes this a generator

    monkeypatch.setattr(client, "stream", always_drops)

    with pytest.raises(ConnectionResetError):
        list(client.follow("s", max_reconnects=2))


def test_follow_does_not_retry_an_answer_the_server_chose_to_give(monkeypatch: pytest.MonkeyPatch) -> None:
    """A revoked token or a deleted session is not something a reconnect will fix."""
    client = _client()

    def refused(session_id, *, after=0):
        raise ManagedAgentsError(401, "invalid_token", "the token is not valid")
        yield  # pragma: no cover

    monkeypatch.setattr(client, "stream", refused)

    with pytest.raises(ManagedAgentsError) as raised:
        list(client.follow("s"))
    assert raised.value.reason == "invalid_token"


# ------------------------------------------------------------- request shape


def test_a_message_becomes_one_user_event(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    captured: dict = {}

    monkeypatch.setattr(
        client,
        "_request",
        lambda method, path, *, body=None, params=None: captured.update(method=method, path=path, body=body) or {},
    )

    client.create_session("agent-1", message="hello")
    assert captured["body"]["initial_events"] == [
        {"type": "user.message", "content": [{"type": "text", "text": "hello"}]}
    ]


def test_unset_fields_are_omitted_rather_than_sent_as_null(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server reads an explicit null as "clear this" on some resources."""
    client = _client()
    captured: dict = {}
    monkeypatch.setattr(
        client, "_request", lambda method, path, *, body=None, params=None: captured.update(body=body) or {}
    )

    client.create_session("agent-1")
    assert set(captured["body"]) == {"agent_id"}


def test_asking_for_both_a_message_and_events_is_a_mistake_worth_naming() -> None:
    with pytest.raises(ValueError):
        _client().create_session("agent-1", message="hi", initial_events=[{"type": "user.message"}])


def test_an_error_keeps_the_servers_reason() -> None:
    """Callers branch on reason; message is for people and is free to change."""
    import urllib.error

    from staffos_managed.client import _error_from

    body = json.dumps({"reason": "session_busy", "message": "a turn is already running"}).encode()
    error = _error_from(urllib.error.HTTPError("u", 409, "Conflict", {}, __import__("io").BytesIO(body)))

    assert (error.status, error.reason) == (409, "session_busy")


def test_an_error_with_no_body_still_has_a_reason() -> None:
    import io as _io
    import urllib.error

    from staffos_managed.client import _error_from

    error = _error_from(urllib.error.HTTPError("u", 502, "Bad Gateway", {}, _io.BytesIO(b"")))
    assert (error.status, error.reason) == (502, "http_error")
