"""What is written to the audit log, and when.

One ``after_request`` hook, registered with ``STAFFOS_AUDIT_LOG_ENABLED``, decides for every
request whether it is worth a row:

* **Changes made in the console** -- every POST, PUT, PATCH and DELETE on the console blueprints
  (upstream's and this codebase's own), whatever its outcome: a refused change is as much a part
  of the record as a made one. Upstream's password sign-in and sign-out are named as such.
* **Bulk reads** -- a GET whose route says it exports or downloads. Everything else a person
  reads is left out: listing pages would drown the changes, and who looked at what is the
  console's access control's question, not this log's.
* **Anything code has noted** with ``note`` -- the portal-access sign-in, which is a GET; a web
  app visit turned away, which is on upstream's ``web`` blueprint.

Two kinds of request are left out on purpose. Token refreshes, which every open tab sends on a
timer. And repeats: the workflow editor saves its draft every few seconds while someone types, so
the same person making the same successful change to the same resource is recorded once a minute
(``REPEAT_WINDOW_SECONDS``). Deletions, failures and sign-ins are never collapsed -- ten failed
sign-ins in a row are the thing to see.

Writing the row must never cost the request its answer: any failure here is logged and dropped.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field

import sqlalchemy as sa
from flask import Response, current_app, g, has_request_context, request

from core.db.session_factory import get_session_maker
from extensions.ext_redis import redis_client
from libs.helper import extract_remote_ip
from libs.login import current_account_with_tenant_optional
from models.account import Account

from .models import AuditEvent, AuditLog

logger = logging.getLogger(__name__)

AUDITED_BLUEPRINTS = frozenset({"console", "staffos_console", "staffos_portal_access"})
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
BULK_READ_MARKERS = ("export", "download")
QUIET_RULES = frozenset({"/console/api/refresh-token"})
REPEAT_WINDOW_SECONDS = 60

_LOGIN_VIEW = "controllers.console.auth.login.LoginApi"
_LOGOUT_VIEW = "controllers.console.auth.login.LogoutApi"
_G_KEY = "_staffos_audit_note"
_REPEAT_PREFIX = "staffos:audit:repeat:"


@dataclass
class Note:
    """What code knows about a request that the request itself does not show."""

    event: str
    account_id: str | None = None
    tenant_id: str | None = None
    external_id: str = ""
    external_name: str = ""
    resource_type: str = ""
    resource_id: str = ""
    detail: dict[str, object] = field(default_factory=dict)


def note(
    event: str,
    *,
    account_id: str | None = None,
    tenant_id: str | None = None,
    external_id: str = "",
    external_name: str = "",
    resource_type: str = "",
    resource_id: str = "",
    **detail: object,
) -> None:
    """Have this request recorded as ``event``, whatever its method or blueprint.

    Harmless while the audit log is off: nothing reads it then.
    """
    if not has_request_context():
        return
    setattr(
        g,
        _G_KEY,
        Note(event, account_id, tenant_id, external_id, external_name, resource_type, resource_id, dict(detail)),
    )


def before_request() -> None:
    """Who is signing out, read while they still are: upstream's sign-out forgets them before
    ``after_request`` gets to ask."""
    if request.method != "POST" or _view_class_name() != _LOGOUT_VIEW:
        return
    try:
        account, tenant_id = current_account_with_tenant_optional()
    except Exception:
        logger.exception("could not read who is signing out")
        return
    if account is not None:
        note(AuditEvent.SIGNOUT, account_id=account.id, tenant_id=tenant_id)


def after_request(response: Response) -> Response:
    try:
        row = entry_for(response)
        if row is not None:
            with get_session_maker()() as session:
                session.add(row)
                session.commit()
    except Exception:
        logger.exception("could not write the audit log entry for %s %s", request.method, request.path)
    return response


def entry_for(response: Response) -> AuditLog | None:
    """The row this request leaves behind, or ``None`` for one not worth recording."""
    noted: Note | None = getattr(g, _G_KEY, None)
    rule = request.url_rule.rule if request.url_rule is not None else ""
    view = _view_class_name()
    if noted is None:
        event = _event_of(rule, view, response.status_code)
        if event is None:
            return None
    else:
        event = noted.event

    account, tenant_id = current_account_with_tenant_optional()
    if account is None and noted is not None and noted.account_id:
        with get_session_maker()() as session:
            account = session.get(Account, noted.account_id)
    if noted is not None and noted.tenant_id:
        tenant_id = noted.tenant_id

    from staffos.portal_access import identity as identities

    identity = identities.current()
    resource_type, resource_id = _resource()
    detail: dict[str, object] = {}
    if request.view_args:
        detail["path_args"] = {key: str(value) for key, value in request.view_args.items()}
    if view == _LOGIN_VIEW:
        # Who tried to sign in: the one thing a failed attempt has to go on. Never the password.
        body = request.get_json(silent=True)
        email = body["email"][:255] if isinstance(body, dict) and isinstance(body.get("email"), str) else ""
        if email:
            detail["email"] = email
        if event == AuditEvent.SIGNIN:
            # Upstream answers 200 with ``result: fail`` to an account no workspace has taken in.
            answer = response.get_json(silent=True)
            if isinstance(answer, dict) and answer.get("result") == "fail":
                event = AuditEvent.SIGNIN_FAILED
                detail["reason"] = "no_workspace"
            elif account is None and email:
                # Signed in, but not yet the request's user: the session starts with the next one.
                account = _account_by_email(email)
    if noted is not None:
        detail.update(noted.detail)
        resource_type = noted.resource_type or resource_type
        resource_id = noted.resource_id or resource_id

    external_id = (noted.external_id if noted else "") or (identity.external_user_id if identity else "")
    external_name = (noted.external_name if noted else "") or (identity.display_name if identity else "")
    row = AuditLog(
        tenant_id=tenant_id or None,
        event=event,
        actor_account_id=account.id if account is not None else None,
        actor_name=(account.name or "")[:255] if account is not None else "",
        actor_email=(account.email or "")[:255] if account is not None else "",
        actor_external_id=external_id[:32],
        actor_external_name=external_name[:255],
        method=request.method,
        route=rule[:255],
        path=request.path[:512],
        resource_type=resource_type[:32],
        resource_id=resource_id[:64],
        status_code=response.status_code,
        ip_address=(extract_remote_ip(request) or "")[:64],
        user_agent=(request.headers.get("User-Agent") or "")[:255],
        detail=json.dumps(detail, ensure_ascii=False),
    )
    if event == AuditEvent.REQUEST and _is_repeat(row):
        return None
    return row


def _event_of(rule: str, view: str | None, status: int) -> str | None:
    if request.blueprint not in AUDITED_BLUEPRINTS or rule in QUIET_RULES:
        return None
    if view == _LOGIN_VIEW and request.method == "POST":
        return AuditEvent.SIGNIN if status < 400 else AuditEvent.SIGNIN_FAILED
    if view == _LOGOUT_VIEW:
        return AuditEvent.SIGNOUT
    if request.method in WRITE_METHODS:
        return AuditEvent.REQUEST
    if request.method == "GET" and any(marker in rule.lower() for marker in BULK_READ_MARKERS):
        return AuditEvent.REQUEST
    return None


def _view_class_name() -> str | None:
    view = current_app.view_functions.get(request.endpoint or "")
    view_class = getattr(view, "view_class", None)
    return f"{view_class.__module__}.{view_class.__qualname__}" if view_class is not None else None


def _account_by_email(email: str) -> Account | None:
    with get_session_maker()() as session:
        return session.scalar(sa.select(Account).where(sa.func.lower(Account.email) == email.lower()).limit(1))


def _resource() -> tuple[str, str]:
    """The outermost id in the path -- ``/apps/<app_id>/...`` is about that app."""
    for key, value in (request.view_args or {}).items():
        if key == "id" or key.endswith("_id"):
            return key.removesuffix("_id") or "resource", str(value)
    return "", ""


def _is_repeat(row: AuditLog) -> bool:
    """A successful non-deletion the same person made to the same thing within the window."""
    if row.method == "DELETE" or row.status_code >= 400 or not row.actor_account_id:
        return False
    signature = "\0".join((row.actor_account_id, row.method, row.route, row.resource_id))
    key = _REPEAT_PREFIX + hashlib.sha256(signature.encode()).hexdigest()
    try:
        first = redis_client.set(key, "1", ex=REPEAT_WINDOW_SECONDS, nx=True)
    except Exception:
        # Without Redis every request is recorded: more rows, nothing missing.
        logger.warning("audit repeat check unavailable; recording")
        return False
    return not first
