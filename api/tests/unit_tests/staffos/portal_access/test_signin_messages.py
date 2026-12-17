"""The language a failed sign-in is reported in.

The sign-in page shows ``?message=`` as it arrives, so the callback has to word it in the language
that page will render in -- which it decides from the ``locale`` cookie, else Accept-Language.
"""

from __future__ import annotations

import urllib.parse

import pytest
from flask import Flask

from controllers.staffos_sso import oauth2


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Cookie": "locale=zh-Hans"}, "zh-Hans"),
        ({"Cookie": "locale=en-US", "Accept-Language": "zh-CN"}, "en-US"),
        ({"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}, "zh-Hans"),
        ({"Accept-Language": "zh"}, "zh-Hans"),
        ({"Accept-Language": "zh-Hans-CN"}, "zh-Hans"),
        ({"Accept-Language": "en-US,zh-CN;q=0.5"}, "en-US"),
        # The console renders these in zh-Hant, for which there is no wording: English, as elsewhere.
        ({"Accept-Language": "zh-TW"}, "en-US"),
        ({"Cookie": "locale=zh-Hant"}, "en-US"),
        ({}, "en-US"),
    ],
)
def test_language_follows_the_console_web(headers: dict[str, str], expected: str):
    with Flask(__name__).test_request_context("/", headers=headers):
        assert oauth2._signin_language() == expected


def test_every_message_has_both_wordings():
    for english, chinese in oauth2.SIGNIN_MESSAGES.values():
        assert english.isascii()
        assert chinese
        assert not chinese.isascii()


def test_failure_redirects_with_the_message_in_the_page_language(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(oauth2.dify_config, "CONSOLE_WEB_URL", "https://studio.example")
    monkeypatch.setattr(oauth2.dify_config, "STAFFOS_PLATFORM_PORTAL_LOGIN_URL", "")
    with Flask(__name__).test_request_context("/", headers={"Cookie": "locale=zh-Hans"}):
        response = oauth2._signin_error(oauth2.PORTAL_REQUIRED, "no SESSION cookie")

    query = urllib.parse.urlsplit(response.location).query
    assert urllib.parse.parse_qs(query)["message"] == ["请先登录门户，再从门户进入本系统。"]
