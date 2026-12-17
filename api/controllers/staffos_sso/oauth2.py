"""Sign-in through the portal-access gateway session the browser already holds.

The stock sign-in page drives this with no frontend change: with SSO enforced it shows one button
(and inside the portal's frame, presses it -- see web/staffos/sso-auto-signin), which asks
``oauth2/login`` for a URL and sends the browser there. The URL is simply ``oauth2/callback`` on
this API; there is no authorization server in between and no code to exchange.

The callback reads the gateway ``STAFFOS_SID`` cookie the browser carries (the portal sets it on the
parent domain both hosts share), verifies it with the gateway as that browser, makes sure the
person has an account in the workspace, and issues the ordinary console session cookies. From
then on ``staffos.portal_access.guard`` re-checks the gateway session on every request.

门户会话缺失或失效时，若已配置门户登录地址，则返回跳转页，将整个窗口带回门户登录。
其他错误仍回到 ``/signin?message=...``，由登录页停止自动重试并显示对应语言的错误。
未配置门户登录地址时保留原提示，避免猜测地址或误跳到服务端网关。

Invitations are not a separate branch: everyone the gateway vouches for joins the one workspace
on first sign-in, so an invite token on the request is ignored.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import urllib.parse

from flask import redirect, render_template, request
from flask_restx import Namespace, Resource
from werkzeug.wrappers import Response

from configs import dify_config
from controllers.console.auth.oauth import _redirect_with_console_session, _safe_console_redirect_target
from extensions.ext_application_services import application_services
from libs.helper import extract_remote_ip
from services.account_errors import AccountRegisterError, SeatsLimitExceededError
from staffos import portal_access
from staffos.audit import recorder as audit
from staffos.audit.models import AuditEvent
from staffos.platform.gateway import StaffOSGatewayClient
from staffos.portal_access import identity as identities
from staffos.portal_access.gateway import (
    GatewayRejectedError,
    GatewaySessionExpiredError,
    GatewayUnavailableError,
)
from staffos.portal_access.provisioning import ProvisioningError, ensure_account

logger = logging.getLogger(__name__)

ns = Namespace("staffos_sso", description="Sign-in through the portal-access gateway session", path="/")

STATE_COOKIE_NAME = "user-oauth2-state"
CALLBACK_PATH = "/console/api/enterprise/sso/oauth2/callback"
# What the Next app router marks its own page-payload fetches with: a header, and a cache-busting
# query parameter (next/dist/client/components/app-router-headers).
RSC_HEADER = "RSC"
RSC_QUERY_PARAM = "_rsc"

INVALID_STATE = "invalid_state"
PORTAL_REQUIRED = "portal_required"
GATEWAY_DOWN = "gateway_down"
SEATS_EXHAUSTED = "seats_exhausted"
GENERIC_FAILURE = "generic_failure"

# English first, then Simplified Chinese: the two languages this deployment's console is used in.
SIGNIN_MESSAGES: dict[str, tuple[str, str]] = {
    INVALID_STATE: (
        "Invalid SSO state. Please try signing in again.",
        "登录状态校验失败，请重新登录。",
    ),
    PORTAL_REQUIRED: (
        "Please sign in to the portal first, then open this console from it.",
        "请先登录门户，再从门户进入本系统。",
    ),
    GATEWAY_DOWN: (
        "The portal cannot be reached right now. Please try again later.",
        "暂时无法连接门户，请稍后再试。",
    ),
    SEATS_EXHAUSTED: (
        "Licensed seats limit exceeded.",
        "授权席位已用完，请联系管理员。",
    ),
    GENERIC_FAILURE: (
        "Single sign-on failed. Please try again or contact your administrator.",
        "单点登录失败，请重试或联系管理员。",
    ),
}

# What the console web resolves to its zh-Hans bundle; zh-TW / zh-HK go to zh-Hant, which has no
# wording here and gets English, as every other locale does.
_SIMPLIFIED_CHINESE = frozenset({"zh", "zh-cn", "zh-sg", "zh-hans"})

client = StaffOSGatewayClient()


def _signin_language() -> str:
    """The language the sign-in page will render in, decided the way the console web decides it.

    Nobody is signed in yet, so the web picks its language from the ``locale`` cookie it writes
    when someone switches language, else from the browser's Accept-Language
    (``web/i18n-config/server.ts``). That cookie reaches this callback because portal-access already
    requires the console web and API to share an origin -- the state cookie checked above needs it.
    """
    tag = request.cookies.get("locale") or request.accept_languages.best or ""
    tag = tag.strip().lower().replace("_", "-")
    return "zh-Hans" if tag in _SIMPLIFIED_CHINESE or tag.startswith("zh-hans-") else "en-US"


def signin_message(code: str) -> str:
    english, chinese = SIGNIN_MESSAGES[code]
    return chinese if _signin_language() == "zh-Hans" else english


def _signin_error(code: str, reason: str = "") -> Response:
    """门户会话失效时返回门户登录；其他失败保留提示，并记录实际原因。"""
    via = portal_access.provider()
    logger.warning("%s sign-in failed: %s", via, reason or code)
    audit.note(AuditEvent.SIGNIN_FAILED, via=via, code=code, reason=reason or code)
    login_url = portal_access.portal_login_url()
    if code == PORTAL_REQUIRED and login_url:
        return _portal_signin_redirect(login_url)
    message = urllib.parse.quote(signin_message(code))
    return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message={message}")


def _portal_signin_redirect(login_url: str) -> Response:
    """普通 302 只会跳转 iframe，因此用同源桥接页通知门户并尝试顶层导航。"""
    chinese = _signin_language() == "zh-Hans"
    nonce = secrets.token_urlsafe(24)
    response = Response(
        render_template(
            "staffos/portal_signin_redirect.html",
            login_url=login_url,
            nonce=nonce,
            language="zh-Hans" if chinese else "en",
            title="正在返回门户登录…" if chinese else "Redirecting to portal sign-in…",
            message="登录已过期，正在前往门户重新登录。"
            if chinese
            else "Your session has ended. Redirecting to portal sign-in.",
            link_text="前往门户登录" if chinese else "Go to portal sign-in",
        ),
        mimetype="text/html",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
        "base-uri 'none'; form-action 'none'"
    )
    response.delete_cookie(STATE_COOKIE_NAME, path="/")
    return response


@ns.route("/oauth2/login")
class PortalAccessLogin(Resource):
    @ns.doc("staffos_sso_oauth2_login")
    @ns.doc(description="Start signing in with the portal-access gateway session")
    def get(self):
        if not portal_access.enabled():
            return {"error": "SSO is not enabled"}, 404
        state = secrets.token_urlsafe(24)
        query = {"state": state}
        redirect_url = request.args.get("redirect_url")
        if redirect_url:
            query["redirect_url"] = redirect_url
        # `state` goes back to the frontend, which sets it as a cookie itself: the console web and
        # API origins may differ, so a cookie set here might not be one the callback ever sees.
        return {"url": f"{dify_config.CONSOLE_API_URL}{CALLBACK_PATH}?{urllib.parse.urlencode(query)}", "state": state}


@ns.route("/oauth2/callback")
class PortalAccessCallback(Resource):
    @ns.doc("staffos_sso_oauth2_callback")
    @ns.doc(description="Finish signing in with the portal-access gateway session")
    def get(self):
        if not portal_access.enabled():
            return {"error": "SSO is not enabled"}, 404

        # The sign-in page goes here with `router.push`. Upstream's SSO URLs are on an identity
        # provider's origin, which the Next router leaves to the browser; this one is on the
        # console's own, so the router fetches it for a page payload instead, follows the redirect
        # and renders the console into the sign-in page's client state -- a spinner that never
        # ends. Anything that is not a page payload makes the router load the same URL for real,
        # so the router's fetch is answered with nothing, before the state is spent.
        if request.headers.get(RSC_HEADER) == "1" or RSC_QUERY_PARAM in request.args:
            return Response("", status=200, mimetype="text/plain")

        # Not a defence for the identity -- that comes from the browser's own gateway session,
        # which no other site can supply -- but it keeps a link from signing somebody in that
        # they did not start from this console's sign-in page.
        state = request.args.get("state") or ""
        stored = request.cookies.get(STATE_COOKIE_NAME) or ""
        if not state or not hmac.compare_digest(state, stored):
            return _signin_error(INVALID_STATE, "state does not match the cookie")

        candidates = identities.candidates_from(request)
        if not candidates:
            return _signin_error(PORTAL_REQUIRED, "no gateway session cookie reached the callback")
        try:
            # Always asked of the gateway, never served from the cache: this is where a session
            # starts, and a sign-in is rare enough to afford the round trip. The browser may hold
            # expired gateway cookies in front of the live one; the first the gateway vouches for wins.
            credentials, identity = identities.verify_any(candidates, client)
        except GatewaySessionExpiredError as exc:
            sessions = f"all {len(candidates)} sessions" if len(candidates) > 1 else "the session"
            return _signin_error(PORTAL_REQUIRED, f"gateway rejected {sessions}: {exc}")
        except GatewayRejectedError as exc:
            return _signin_error(GENERIC_FAILURE, f"gateway rejected sign-in: {exc}")
        except GatewayUnavailableError:
            return _signin_error(GATEWAY_DOWN, "gateway unavailable")
        identities.store(credentials, identity)

        ip_address = extract_remote_ip(request)
        try:
            account = ensure_account(identity, ip_address=ip_address)
        except SeatsLimitExceededError:
            return _signin_error(SEATS_EXHAUSTED, "the licence has no seat left")
        except (ProvisioningError, AccountRegisterError) as exc:
            return _signin_error(GENERIC_FAILURE, f"no account for gateway user {identity.external_user_id}: {exc}")

        tokens = application_services().accounts.lifecycle.login(account.id, ip_address=ip_address)
        target = _safe_console_redirect_target(request.args.get("redirect_url") or None)
        logger.info("gateway user %s signed in as account %s", identity.external_user_id, account.id)
        audit.note(
            AuditEvent.SIGNIN,
            account_id=account.id,
            external_id=identity.external_user_id,
            external_name=identity.display_name,
            via=portal_access.provider(),
        )
        response = _redirect_with_console_session(tokens, target)
        # One state per sign-in: leaving the cookie behind would let a later callback replay it.
        response.delete_cookie(STATE_COOKIE_NAME, path="/")
        return response
