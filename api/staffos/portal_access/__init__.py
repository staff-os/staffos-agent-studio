"""基于 StaffOS Platform 会话的控制台及发布页访问控制。"""

from staffos.platform import enabled, gateway_url, portal_login_url, product_key, session_cookie_name

__all__ = ["app_key", "enabled", "gateway_url", "portal_login_url", "provider", "session_cookie_name"]

EMAIL_DOMAIN = "staffos.invalid"
IDENTITY_TTL_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 10.0


def provider() -> str:
    """新会话只认 StaffOS IAM 的账号绑定。"""
    return "staffos"


def app_key() -> str:
    """返回门户注册的产品键，用于解释当前会话的权限码。"""
    return product_key()
