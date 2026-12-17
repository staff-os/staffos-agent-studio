"""The sign-in callback, as the Next router reaches it.

The console's sign-in page goes to the SSO URL with ``router.push``. For portal-access that URL is the
callback on the console's own origin, so the router fetches it as a page payload -- and rendering
what it finds leaves the page on a spinner. The callback answers that fetch with something that is
not a payload, which makes the router load the URL for real, and spends nothing doing so.
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path

import pytest
from flask import Flask

from controllers.staffos_sso import oauth2
from staffos.portal_access.gateway import GatewayRejectedError, GatewaySessionExpiredError, GatewayUnavailableError
from staffos.portal_access.provisioning import ProvisioningError
from tests.unit_tests.staffos.portal_access.support import make_identity

CALLBACK = f"{oauth2.CALLBACK_PATH}?state=abc"
PORTAL_LOGIN = "https://portal.example/base/#/login"


@pytest.fixture(autouse=True)
def portal_access_on(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(oauth2.portal_access, "enabled", lambda: True)
    monkeypatch.setattr(oauth2.dify_config, "CONSOLE_WEB_URL", "https://studio.example")
    monkeypatch.setattr(oauth2.dify_config, "STAFFOS_PLATFORM_PORTAL_LOGIN_URL", PORTAL_LOGIN)


@pytest.fixture
def gateway_untouched(monkeypatch: pytest.MonkeyPatch):
    def _verify(*_args, **_kwargs):
        raise AssertionError("the router's fetch must not reach the gateway")

    monkeypatch.setattr(oauth2.client, "verify", _verify)


def _callback(path: str, headers: dict[str, str]):
    app = Flask(__name__, template_folder=str(Path(oauth2.__file__).parents[2] / "templates"))
    with app.test_request_context(path, headers=headers):
        return oauth2.PortalAccessCallback().get()


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        (CALLBACK, {"RSC": "1", "Cookie": "user-oauth2-state=abc; STAFFOS_SID=s"}),
        (f"{CALLBACK}&_rsc=1syh9", {"Cookie": "user-oauth2-state=abc; STAFFOS_SID=s"}),
    ],
)
@pytest.mark.usefixtures("gateway_untouched")
def test_the_routers_fetch_gets_no_page_payload_and_spends_nothing(path: str, headers: dict[str, str]):
    response = _callback(path, headers)

    # Not text/x-component, so the router falls back to loading the same URL in the browser.
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert response.get_data() == b""
    # The state cookie is still there for that real load to check.
    assert "user-oauth2-state" not in response.headers.get("Set-Cookie", "")


def test_a_real_load_goes_through_the_usual_checks():
    # Past the router check: a mismatched state is turned away the usual way.
    response = _callback(CALLBACK, {"Cookie": "user-oauth2-state=other"})

    assert response.status_code == 302
    assert response.location.startswith("https://studio.example/signin?message=")


def _message(response) -> str:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(response.location).query)["message"][0]


class TestSeveralSessions:
    """The browser can send a dead SESSION cookie ahead of the one the portal just set."""

    HEADERS = {"Cookie": "user-oauth2-state=abc; STAFFOS_SID=dead; STAFFOS_SID=live", "User-Agent": "UA/1"}

    @pytest.fixture
    def asked(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        asked: list[str] = []

        def verify(session_id: str, _user_agent: str):
            asked.append(session_id)
            if session_id != "live":
                raise GatewayRejectedError("no gateway session")
            return make_identity("1001")

        monkeypatch.setattr(oauth2.client, "verify", verify)
        return asked

    @pytest.mark.usefixtures("fake_redis")
    def test_the_live_session_signs_in(self, asked: list[str], monkeypatch: pytest.MonkeyPatch):
        provisioned: list[str] = []

        def ensure_account(identity, **_kwargs):
            provisioned.append(identity.external_user_id)
            # Stop here: past the gateway is all this test is about.
            raise ProvisioningError("stop")

        monkeypatch.setattr(oauth2, "ensure_account", ensure_account)
        response = _callback(CALLBACK, self.HEADERS)

        assert asked == ["dead", "live"]
        assert provisioned == ["1001"]
        assert _message(response) == oauth2.SIGNIN_MESSAGES[oauth2.GENERIC_FAILURE][0]

    def test_every_session_refused_asks_for_the_portal(self, monkeypatch: pytest.MonkeyPatch):
        def verify(*_: str):
            raise GatewaySessionExpiredError("gone")

        monkeypatch.setattr(oauth2.client, "verify", verify)
        response = _callback(CALLBACK, self.HEADERS)

        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert f'href="{PORTAL_LOGIN}" target="_top"' in response.get_data(as_text=True)


@pytest.mark.usefixtures("gateway_untouched")
@pytest.mark.parametrize(("language", "text"), [("zh-CN", "前往门户登录"), ("en-US", "Go to portal sign-in")])
def test_missing_session_returns_a_localized_portal_redirect(language: str, text: str):
    response = _callback(CALLBACK, {"Cookie": "user-oauth2-state=abc", "Accept-Language": language})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert text in html
    assert f'href="{PORTAL_LOGIN}" target="_top"' in html
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    nonce = response.headers["Content-Security-Policy"].split("script-src 'nonce-", 1)[1].split("'", 1)[0]
    assert f'<script nonce="{nonce}">' in html
    assert "user-oauth2-state=;" in response.headers["Set-Cookie"]


def test_gateway_outage_remains_an_error_instead_of_sending_user_to_login(monkeypatch: pytest.MonkeyPatch):
    def unavailable(*_args):
        raise GatewayUnavailableError("offline")

    monkeypatch.setattr(oauth2.client, "verify", unavailable)
    response = _callback(CALLBACK, {"Cookie": "user-oauth2-state=abc; STAFFOS_SID=s", "User-Agent": "UA/1"})
    assert response.status_code == 302
    assert _message(response) == oauth2.SIGNIN_MESSAGES[oauth2.GATEWAY_DOWN][0]


@pytest.mark.parametrize("sessions", ["STAFFOS_SID=dead; STAFFOS_SID=denied", "STAFFOS_SID=denied; STAFFOS_SID=dead"])
def test_permission_denial_is_not_hidden_by_an_expired_cookie(sessions: str, monkeypatch: pytest.MonkeyPatch):
    def verify(session_id: str, _user_agent: str):
        if session_id == "dead":
            raise GatewaySessionExpiredError("no gateway session")
        raise GatewayRejectedError("this user has no access to the application")

    monkeypatch.setattr(oauth2.client, "verify", verify)
    response = _callback(CALLBACK, {"Cookie": f"user-oauth2-state=abc; {sessions}", "User-Agent": "UA/1"})
    assert response.status_code == 302
    assert _message(response) == oauth2.SIGNIN_MESSAGES[oauth2.GENERIC_FAILURE][0]


def test_request_cannot_override_portal_destination():
    response = _callback(
        f"{CALLBACK}&redirect_url=https://evil.example&portal_login_url=https://evil.example",
        {"Cookie": "user-oauth2-state=abc", "Host": "evil.example", "Referer": "https://evil.example"},
    )
    html = response.get_data(as_text=True)
    assert PORTAL_LOGIN in html
    assert "evil.example" not in html


def test_configured_url_is_escaped_in_html_and_script(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        oauth2.dify_config,
        "STAFFOS_PLATFORM_PORTAL_LOGIN_URL",
        'https://portal.example/#/login?next=</script><script>alert("x")</script>',
    )
    response = _callback(CALLBACK, {"Cookie": "user-oauth2-state=abc"})
    html = response.get_data(as_text=True)
    assert "</script><script>" not in html
    assert "&lt;/script&gt;" in html
    assert r"\u003c/script\u003e" in html


def test_disabled_integration_never_redirects_to_portal(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(oauth2.portal_access, "enabled", lambda: False)
    assert _callback(CALLBACK, {}) == ({"error": "SSO is not enabled"}, 404)
