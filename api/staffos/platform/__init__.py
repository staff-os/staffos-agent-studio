"""StaffOS Platform integration (platform-gateway + platform-iam + platform-portal).

Adapts AgentStudio to ``staffos-platform``:
* ``gateway``   -- verifies ``STAFFOS_SID`` sessions via ``GET /auth/me``, syncs logout via
                   ``POST /auth/logout``, and reads orgs/users via ``/api/iam/orgs/tree`` and
                   ``/api/iam/users`` so the existing resource-grant and WebApp access-control
                   pipeline works seamlessly against StaffOS IAM.
* ``manifest``  -- renders ``/.well-known/staffos-manifest.yaml`` conforming to StaffOS
                   ``product-manifest.schema.json`` (v1.0) with canonical ``X-Manifest-Sha256``.
* ``nacos``     -- optional Nacos 2.5 authenticated instance registration and heartbeat so
                   ``platform-iam`` discovers AgentStudio automatically.
"""

from __future__ import annotations

from configs import dify_config


def enabled() -> bool:
    return bool(dify_config.STAFFOS_PLATFORM_ENABLED)


def gateway_url() -> str:
    return dify_config.STAFFOS_PLATFORM_GATEWAY_URL


def product_key() -> str:
    return dify_config.STAFFOS_PLATFORM_PRODUCT_KEY


def session_cookie_name() -> str:
    return dify_config.STAFFOS_PLATFORM_SESSION_COOKIE_NAME


def portal_login_url() -> str:
    return dify_config.STAFFOS_PLATFORM_PORTAL_LOGIN_URL


def session_headers(session_id: str, user_agent: str) -> dict[str, str]:
    """为已校验格式的门户会话生成请求头，并保留浏览器提供的 User-Agent。"""
    headers = {"Cookie": f"{session_cookie_name()}={session_id}"}
    if user_agent:
        headers["User-Agent"] = user_agent
    return headers
