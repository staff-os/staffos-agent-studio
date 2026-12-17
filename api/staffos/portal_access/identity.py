"""The verified identity behind a request, and the short cache that keeps it cheap.

A ``VerifiedIdentity`` is only ever produced by ``StaffOSGatewayClient`` from the gateway's answer for
one session. It is cached in Redis under a key derived from that session and the provider name, for ``IDENTITY_TTL_SECONDS``. That bound is the whole consistency story: a portal
sign-out, a disabled account or a moved person takes effect here within one TTL, and nothing in
this module ever extends an entry or serves one past its expiry.

No database row, no lock: the hot path is one Redis GET. The session itself is never stored --
only an HMAC of it, keyed with this deployment's SECRET_KEY, so a Redis dump yields nothing that
works against the gateway.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from flask import Request, g, has_request_context

from configs import dify_config
from extensions.ext_redis import redis_client

from . import IDENTITY_TTL_SECONDS, provider, session_cookie_name

if TYPE_CHECKING:
    from staffos.platform.gateway import StaffOSGatewayClient

logger = logging.getLogger(__name__)

_CACHE_PREFIX = "staffos:portal_access:identity:"
_G_KEY = "_staffos_portal_access_identity"
_G_CREDENTIALS_KEY = "_staffos_portal_access_credentials"

# How many of the browser's ``STAFFOS_SID`` cookies are tried. Bounds the gateway calls a request can
# cost when none of them is cached; a browser holding more than this is not one a person uses.
MAX_SESSION_CANDIDATES = 4


@dataclass(frozen=True)
class VerifiedIdentity:
    external_user_id: str
    user_name: str
    display_name: str
    org_ids: frozenset[str]
    # Each org's id path from the root, e.g. "1.12.123." -- which is what makes a grant on an
    # organization "including everything below it" answerable without any copy of the tree.
    org_styles: frozenset[str]
    function_codes: frozenset[str]
    expires_at: datetime | None = None
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def org_ancestor_ids(self) -> frozenset[str]:
        """Every organization this person sits in or below, own organizations included."""
        return frozenset(part for style in self.org_styles for part in style.split(".") if part)

    def to_json(self) -> str:
        return json.dumps(
            {
                "external_user_id": self.external_user_id,
                "user_name": self.user_name,
                "display_name": self.display_name,
                "org_ids": sorted(self.org_ids),
                "org_styles": sorted(self.org_styles),
                "function_codes": sorted(self.function_codes),
                "expires_at": self.expires_at.isoformat() if self.expires_at else None,
                "observed_at": self.observed_at.isoformat(),
            }
        )

    @classmethod
    def from_json(cls, raw: str | bytes) -> VerifiedIdentity:
        data = json.loads(raw)
        return cls(
            external_user_id=data["external_user_id"],
            user_name=data["user_name"],
            display_name=data["display_name"],
            org_ids=frozenset(data["org_ids"]),
            org_styles=frozenset(data["org_styles"]),
            function_codes=frozenset(data["function_codes"]),
            expires_at=datetime.fromisoformat(data["expires_at"]) if data["expires_at"] else None,
            observed_at=datetime.fromisoformat(data["observed_at"]),
        )


@dataclass(frozen=True)
class GatewayCredentials:
    """The two values every gateway call needs. Request-local; never persisted or logged."""

    session_id: str = field(repr=False)
    user_agent: str = field(repr=False)


def candidates_from(request: Request) -> list[GatewayCredentials]:
    """Every gateway session the browser sent, in the order it sent them.

    A browser can hold several ``STAFFOS_SID`` cookies at once: same name, different domain or path --
    another gateway on a sibling domain, or one left behind when a gateway's cookie domain changed.
    It sends all of them, the oldest first, and signing in to the portal again only replaces the
    one in the portal's own scope. So the first is often a dead session, and only trying each one
    finds the live session without the person having to clear their cookies.
    """
    user_agent = request.headers.get("User-Agent") or ""
    # 允许浏览器省略 User-Agent，拒绝可能改变 Cookie 或请求头结构的字符。
    if user_agent and not _header_safe(user_agent):
        return []
    seen: set[str] = set()
    candidates: list[GatewayCredentials] = []
    cookie_name = session_cookie_name()
    for raw in request.cookies.getlist(cookie_name):
        session_id = raw.strip()
        if not session_id or session_id in seen or not _cookie_value_safe(session_id):
            continue
        seen.add(session_id)
        candidates.append(GatewayCredentials(session_id, user_agent))
        if len(candidates) == MAX_SESSION_CANDIDATES:
            break
    return candidates


def credentials_from(request: Request) -> GatewayCredentials | None:
    """The session to act as for this request.

    The one the guard settled on, once it has (``remember_for_request``); before that, the first
    the browser sent.
    """
    settled = getattr(g, _G_CREDENTIALS_KEY, None) if has_request_context() else None
    if isinstance(settled, GatewayCredentials):
        return settled
    candidates = candidates_from(request)
    return candidates[0] if candidates else None


def _header_safe(value: str) -> bool:
    return all(32 <= ord(char) < 127 for char in value)


def _cookie_value_safe(value: str) -> bool:
    return all(0x21 <= ord(char) < 0x7F and char not in '";,\\' for char in value)


def _cache_key(credentials: GatewayCredentials) -> str:
    message = f"{provider()}\0{dify_config.STAFFOS_PLATFORM_TENANT_ID}\0{credentials.session_id}".encode()
    digest = hmac.new(dify_config.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()
    return _CACHE_PREFIX + digest


def resolve(credentials: GatewayCredentials, client: StaffOSGatewayClient) -> tuple[VerifiedIdentity, bool]:
    """The identity behind these credentials, and whether it was just asked of the gateway.

    From cache when there is a live entry, otherwise from the gateway and then cached. Raises
    whatever the client raises. A failed verification is never cached, so the next request asks
    again rather than being refused (or allowed) on a stale answer.
    """
    cached = _cached(credentials)
    if cached is not None:
        return cached, False

    identity = client.verify(credentials.session_id, credentials.user_agent)
    redis_client.setex(_cache_key(credentials), IDENTITY_TTL_SECONDS, identity.to_json())
    return identity, True


def resolve_any(
    candidates: Sequence[GatewayCredentials], client: StaffOSGatewayClient, expected_user_id: str | None
) -> tuple[GatewayCredentials, VerifiedIdentity, bool]:
    """``resolve`` over the browser's sessions: which one is live, who it is, and whether just asked.

    When there are several, cached answers are looked at first, so a dead session in front of a live
    one costs Redis GETs, not a gateway call per request. ``expected_user_id`` is the gateway user
    the console account is linked to: a session of that user is preferred over a live one of
    somebody else, which is returned only when there is no such session (and the caller then refuses
    it); ``None`` takes the first live session. Raises ``GatewayUnavailableError`` as soon as the
    gateway cannot be asked, and the first refusal when every session is refused.
    """
    # One session -- nearly every request -- is exactly ``resolve``, which reads the cache itself.
    for credentials in candidates if len(candidates) > 1 else ():
        cached = _cached(credentials)
        if cached is not None and expected_user_id in (None, cached.external_user_id):
            return credentials, cached, False

    from .gateway import GatewayRejectedError  # the gateway module imports this one

    rejection: GatewayRejectedError | None = None
    other: tuple[GatewayCredentials, VerifiedIdentity, bool] | None = None
    for credentials in candidates:
        try:
            identity, fresh = resolve(credentials, client)
        except GatewayRejectedError as exc:
            rejection = rejection or exc
            continue
        if expected_user_id in (None, identity.external_user_id):
            return credentials, identity, fresh
        other = other or (credentials, identity, fresh)
    if other is not None:
        return other
    raise rejection or GatewayRejectedError("no gateway session")


def verify_any(
    candidates: Sequence[GatewayCredentials], client: StaffOSGatewayClient
) -> tuple[GatewayCredentials, VerifiedIdentity]:
    """The first of the browser's sessions the gateway vouches for, always asked, never cached.

    登录时现查网关；网关不可用时立即抛出异常。全部拒绝时优先保留权限等非会话错误，
    避免过期 Cookie 掩盖有效会话的权限问题，导致重新登录也无法解决的跳转。
    """
    from .gateway import GatewayRejectedError, GatewaySessionExpiredError  # 避免与 gateway 的循环导入

    rejection: GatewayRejectedError | None = None
    for credentials in candidates:
        try:
            return credentials, client.verify(credentials.session_id, credentials.user_agent)
        except GatewayRejectedError as exc:
            if rejection is None or isinstance(rejection, GatewaySessionExpiredError):
                rejection = exc
    raise rejection or GatewaySessionExpiredError("no gateway session")


def _cached(credentials: GatewayCredentials) -> VerifiedIdentity | None:
    raw = redis_client.get(_cache_key(credentials))
    if not raw:
        return None
    try:
        identity = VerifiedIdentity.from_json(raw)
    except (ValueError, KeyError, TypeError):
        logger.warning("discarding an unreadable portal-access identity cache entry")
        return None
    if identity.expires_at is not None and identity.expires_at <= datetime.now(UTC):
        return None
    return identity


def store(credentials: GatewayCredentials, identity: VerifiedIdentity) -> None:
    redis_client.setex(_cache_key(credentials), IDENTITY_TTL_SECONDS, identity.to_json())


def forget(credentials: GatewayCredentials) -> None:
    redis_client.delete(_cache_key(credentials))


def remember_for_request(identity: VerifiedIdentity, credentials: GatewayCredentials) -> None:
    """Record who the request is and which of the browser's sessions vouched for them."""
    setattr(g, _G_KEY, identity)
    setattr(g, _G_CREDENTIALS_KEY, credentials)


def current() -> VerifiedIdentity | None:
    """The identity the guard verified for this request, if any.

    ``None`` outside a request, and for requests the guard did not cover -- background work,
    service API calls. Policy code treats ``None`` as "no portal-access subject", never as "allow".
    """
    if not has_request_context():
        return None
    value = getattr(g, _G_KEY, None)
    return value if isinstance(value, VerifiedIdentity) else None
