"""The gateway address setting: where identity checks go, so a bad value must stop the server."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from configs.staffos import DEFAULT_STAFFOS_GATEWAY_URL, StaffOSPlatformConfig


def _gateway(value: object) -> str:
    return StaffOSPlatformConfig(STAFFOS_PLATFORM_GATEWAY_URL=value).STAFFOS_PLATFORM_GATEWAY_URL  # type: ignore[arg-type]


def test_unset_means_the_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("STAFFOS_PLATFORM_GATEWAY_URL", raising=False)
    assert StaffOSPlatformConfig().STAFFOS_PLATFORM_GATEWAY_URL == DEFAULT_STAFFOS_GATEWAY_URL


@pytest.mark.parametrize("value", [None, "", "   "])
def test_blank_means_the_default(value: object):
    assert _gateway(value) == DEFAULT_STAFFOS_GATEWAY_URL


def test_surrounding_space_and_trailing_slashes_are_dropped():
    assert _gateway("  https://gw.example.com:8443/base//  ") == "https://gw.example.com:8443/base"


def test_read_from_the_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STAFFOS_PLATFORM_GATEWAY_URL", "http://10.0.0.8:9000/")
    assert StaffOSPlatformConfig().STAFFOS_PLATFORM_GATEWAY_URL == "http://10.0.0.8:9000"


@pytest.mark.parametrize(
    "value",
    ["gw.example.com", "ftp://gw.example.com", "http://", "http://gw/?appKey=x", "http://gw/#top"],
)
def test_malformed_addresses_are_refused(value: str):
    with pytest.raises(ValidationError):
        _gateway(value)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_blank_portal_url_keeps_the_legacy_notice(value: str | None):
    config = StaffOSPlatformConfig(STAFFOS_PLATFORM_PORTAL_LOGIN_URL=value)  # type: ignore[arg-type]
    assert config.STAFFOS_PLATFORM_PORTAL_LOGIN_URL == ""


@pytest.mark.parametrize("value", ["https://portal.example/#/login", "http://portal.example:8080/base/login?lang=zh"])
def test_portal_login_url_preserves_path_query_and_fragment(value: str):
    config = StaffOSPlatformConfig(STAFFOS_PLATFORM_PORTAL_LOGIN_URL=f"  {value}  ")
    assert value == config.STAFFOS_PLATFORM_PORTAL_LOGIN_URL


@pytest.mark.parametrize(
    "value",
    [
        "//evil.example/login",
        "javascript:alert(1)",
        "https://",
        "https://user:pass@portal.example/login",
        "https://portal.example\\@evil.example/login",
        "https://portal.example/\nlogin",
        "https://portal.example:bad/login",
        "https://portal.example:99999/login",
    ],
)
def test_invalid_portal_login_urls_are_refused(value: str):
    with pytest.raises(ValidationError):
        StaffOSPlatformConfig(STAFFOS_PLATFORM_PORTAL_LOGIN_URL=value)


def test_portal_login_url_is_read_from_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STAFFOS_PLATFORM_PORTAL_LOGIN_URL", "https://portal.example/#/login")
    assert StaffOSPlatformConfig().STAFFOS_PLATFORM_PORTAL_LOGIN_URL == "https://portal.example/#/login"
