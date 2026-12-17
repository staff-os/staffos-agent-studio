"""StaffOS Platform 门户目录及会话校验使用的类型。"""

from __future__ import annotations

from dataclasses import dataclass

_MIN_LONG = -(2**63)
_MAX_LONG = 2**63 - 1
MAX_ORGS = 5000
MAX_USERS = 100


class GatewayRejectedError(Exception):
    """The gateway answered and the answer is no."""


class GatewaySessionExpiredError(GatewayRejectedError):
    """门户会话缺失或失效，需要重新登录；与权限拒绝分开处理。"""


class GatewayUnavailableError(Exception):
    """The gateway could not be asked, or answered with something unusable."""


@dataclass(frozen=True)
class DirectoryOrg:
    id: str
    name: str
    style: str
    parent_id: str | None


@dataclass(frozen=True)
class DirectoryUser:
    id: str
    name: str
    user_name: str
    org_styles: frozenset[str]


def identifier(value: object) -> str:
    """将 IAM 的整数 ID 统一为字符串，避免大整数经过浮点数时丢失精度。"""
    if type(value) is int:
        number = value
    elif isinstance(value, str) and value.isascii() and value.removeprefix("-").isdecimal():
        number = int(value)
    else:
        raise GatewayRejectedError("malformed identifier")
    if number == 0 or not _MIN_LONG <= number <= _MAX_LONG:
        raise GatewayRejectedError("malformed identifier")
    return str(number)
