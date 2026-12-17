"""门户授权共享的 IAM 标识校验。"""

import pytest

from staffos.platform.gateway import StaffOSGatewayClient
from staffos.portal_access.gateway import GatewayRejectedError, identifier


def test_large_ids_are_not_rounded():
    value = 2**60 + 1
    assert identifier(value) == str(value)
    assert identifier(str(value)) == str(value)


@pytest.mark.parametrize("value", [None, 0, "0", "-0", 1.0, True, "", "-", "+1", "12a", "1e3", 2**63])
def test_malformed_ids_are_refused(value: object):
    with pytest.raises(GatewayRejectedError):
        identifier(value)


def test_gateway_url_prefers_the_explicit_value(config_overrides):
    config_overrides(STAFFOS_PLATFORM_GATEWAY_URL="http://configured")
    assert StaffOSGatewayClient().base_url == "http://configured"
    assert StaffOSGatewayClient("http://explicit/").base_url == "http://explicit"
