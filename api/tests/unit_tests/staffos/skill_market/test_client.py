"""The SkillHub client against a mock transport: what it sends, and what it makes of answers."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from staffos.portal_access.identity import GatewayCredentials
from staffos.skill_market import client as client_module
from staffos.skill_market.client import SkillHubClient, SkillHubError

BASE = "http://gateway.example.com/skillhub"
CREDENTIALS = GatewayCredentials("session-1", "Mozilla/5.0 browser")


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Callable[[Callable[[httpx.Request], httpx.Response]], list]:
    """Route the client's requests to a handler; returns the list the requests are recorded in."""
    real_client = httpx.Client

    def serve(handler: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
        seen: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        monkeypatch.setattr(
            client_module.httpx,
            "Client",
            lambda **kwargs: real_client(transport=httpx.MockTransport(record), **kwargs),
        )
        return seen

    return serve


def _ok(data: object) -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "msg": "ok", "data": data})


def test_reads_carry_the_session_and_the_browser_user_agent(served):
    seen = served(lambda _request: _ok({"items": [], "total": 0}))

    SkillHubClient(BASE).search(CREDENTIALS, q="评审", namespace="team", page=0, size=20)

    request = seen[0]
    assert request.url.path == "/skillhub/api/web/skills"
    assert request.url.params["q"] == "评审"
    assert request.url.params["sort"] == "relevance"
    assert request.headers["Cookie"] == "STAFFOS_SID=session-1"
    assert request.headers["User-Agent"] == "Mozilla/5.0 browser"


def test_coordinates_are_single_encoded_segments(served):
    seen = served(lambda _request: _ok({"version": "1.0.0", "fingerprint": "sha256:x"}))

    SkillHubClient(BASE).resolve(CREDENTIALS, "团队", "a/b", None)

    assert seen[0].url.raw_path.decode().startswith("/skillhub/api/cli/v1/skills/%E5%9B%A2%E9%98%9F/a%2Fb/resolve")


@pytest.mark.parametrize(
    ("status", "code", "answered"),
    [
        (401, "skill_market_session_refused", 403),
        (403, "skill_market_forbidden", 403),
        (404, "skill_market_not_found", 404),
        (429, "skill_market_rate_limited", 429),
        (400, "skill_market_rejected", 400),
        (502, "skill_market_unavailable", 503),
    ],
)
def test_error_statuses_become_console_errors(served, status, code, answered):
    served(lambda _request: httpx.Response(status, json={"code": status, "msg": "nope"}))

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).detail(CREDENTIALS, "team", "x")

    assert (raised.value.code, raised.value.status) == (code, answered)


def test_a_non_zero_envelope_code_is_an_error(served):
    served(lambda _request: httpx.Response(200, json={"code": 1, "msg": "bad"}))

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).detail(CREDENTIALS, "team", "x")

    assert raised.value.code == "skill_market_error"


def test_an_unreachable_market_is_unavailable(served):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    served(refuse)

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).detail(CREDENTIALS, "team", "x")

    assert raised.value.status == 503


def test_resolve_without_a_fingerprint_is_refused(served):
    served(lambda _request: _ok({"version": "1.0.0"}))

    with pytest.raises(SkillHubError):
        SkillHubClient(BASE).resolve(CREDENTIALS, "team", "x", "1.0.0")


def test_check_updates_posts_the_installed_skills(served):
    seen = served(lambda _request: _ok({"results": [{"namespace": "team", "slug": "x", "hasUpdate": True}]}))
    installed = [{"namespace": "team", "slug": "x", "version": "1.0.0", "fingerprint": "sha256:a"}]

    results = SkillHubClient(BASE).check_updates(CREDENTIALS, installed)

    assert seen[0].method == "POST"
    assert seen[0].url.path == "/skillhub/api/cli/v1/skills/check-updates"
    assert results == [{"namespace": "team", "slug": "x", "hasUpdate": True}]


def test_download_follows_one_redirect_without_the_session(served):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "objects.example.com":
            return httpx.Response(200, content=b"PK-package")
        return httpx.Response(302, headers={"location": "http://objects.example.com/b/x.zip?sig=1"})

    seen = served(handler)

    data = SkillHubClient(BASE).download(CREDENTIALS, "team", "x", "1.0.0", max_bytes=1024)

    assert data == b"PK-package"
    assert seen[0].headers["Cookie"] == "STAFFOS_SID=session-1"
    assert "Cookie" not in seen[1].headers
    assert seen[1].url.params["sig"] == "1"


def test_download_refuses_a_second_redirect(served):
    served(lambda _request: httpx.Response(302, headers={"location": "http://objects.example.com/again"}))

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).download(CREDENTIALS, "team", "x", "1.0.0", max_bytes=1024)

    assert raised.value.code == "skill_market_error"


def test_download_stops_past_the_size_limit(served):
    served(lambda _request: httpx.Response(200, content=b"x" * 2048))

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).download(CREDENTIALS, "team", "x", "1.0.0", max_bytes=1024)

    assert (raised.value.code, raised.value.status) == ("archive_too_large", 413)


def _gateway_no_session(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(401, json={"message": "Session expired"})


def test_the_gateway_turning_the_session_away_is_a_refused_session(served):
    served(_gateway_no_session)

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).detail(CREDENTIALS, "team", "x")

    assert (raised.value.code, raised.value.status) == ("skill_market_session_refused", 403)


def test_a_file_read_answered_by_the_gateway_is_not_taken_for_the_file(served):
    served(_gateway_no_session)

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).file_text(CREDENTIALS, "team", "x", "1.0.0", "SKILL.md")

    assert raised.value.code == "skill_market_session_refused"


def test_a_download_answered_by_the_gateway_is_not_taken_for_the_package(served):
    served(_gateway_no_session)

    with pytest.raises(SkillHubError) as raised:
        SkillHubClient(BASE).download(CREDENTIALS, "team", "x", "1.0.0", max_bytes=1024)

    assert raised.value.code == "skill_market_session_refused"
