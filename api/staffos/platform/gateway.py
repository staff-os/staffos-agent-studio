"""Gateway client speaking the StaffOS Platform HTTP contract.

Talks to ``platform-gateway`` (default ``http://platform-gateway:20000``) carrying the browser's
``STAFFOS_SID`` BFF cookie:

* ``GET /auth/me`` -- validates the Redis BFF session (with silent OAuth 2.1 refresh-token
  renewal inside ``platform-gateway``) and returns ``{user, roles, superAdmin, permissions,
  products}``. Returns 401 when the session is missing/expired or the IAM user is disabled.
* ``POST /auth/logout`` -- terminates the BFF Redis session in ``platform-gateway``.
* ``GET /api/iam/orgs/tree`` -- returns the tenant's organization tree with ``orgPath``
  (e.g. ``/1/100/``), converted to the dot-terminated ``style`` (``1.100.``) used by
  ``staffos.portal_access.policy`` for subtree grant matching.
* ``GET /api/iam/users`` & ``GET /api/iam/users/{id}`` -- browses and resolves users for
  resource-grant pickers (requires ``superAdmin`` or ``iam:user:list`` in StaffOS IAM).

All errors map onto the same ``GatewaySessionExpiredError`` / ``GatewayRejectedError`` /
``GatewayUnavailableError`` hierarchy as ``staffos.portal_access.gateway`` so the guard,
SSO callback, WebApp gate, and grants API work with the same failure semantics.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Mapping
from typing import Any

import httpx

from configs import dify_config
from staffos.portal_access import HTTP_TIMEOUT_SECONDS
from staffos.portal_access.gateway import (
    MAX_ORGS,
    MAX_USERS,
    DirectoryOrg,
    DirectoryUser,
    GatewayRejectedError,
    GatewaySessionExpiredError,
    GatewayUnavailableError,
    identifier,
)
from staffos.portal_access.identity import VerifiedIdentity
from staffos.portal_access.policy import (
    AGENT_FUNCTION_CODES,
    CREATE_FUNCTION_CODE,
    WORKSPACE_ADMIN_FUNCTION_CODE,
)

from . import gateway_url, product_key, session_headers

logger = logging.getLogger(__name__)

_SUCCESS = 200
_SUPER_ADMIN_ROLE = "ROLE_SUPER_ADMIN"
_ALL_SUPER_ADMIN_CODES = frozenset(
    {WORKSPACE_ADMIN_FUNCTION_CODE, CREATE_FUNCTION_CODE, *AGENT_FUNCTION_CODES.values()}
)


def _mapping(value: object) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise GatewayRejectedError("unexpected response shape")
    return value


def org_path_to_style(org_path: object, org_id: str) -> str:
    """Convert StaffOS ``orgPath`` (``/1/100/``) to dot-terminated ``style`` (``1.100.``).

    Falls back to ``"{org_id}."`` when ``orgPath`` is absent, while rejecting malformed paths
    that do not end with ``org_id``.
    """
    if org_path is None or (isinstance(org_path, str) and not org_path.strip()):
        return f"{org_id}."
    if not isinstance(org_path, str):
        raise GatewayRejectedError("malformed organization path")
    raw_parts = [part for part in org_path.strip().split("/") if part]
    if not raw_parts:
        return f"{org_id}."
    try:
        canonical = [identifier(part) for part in raw_parts]
    except GatewayRejectedError:
        raise GatewayRejectedError("malformed organization path") from None
    if canonical[-1] != org_id:
        raise GatewayRejectedError("malformed organization path")
    return ".".join(canonical) + "."


def _optional_id(value: object) -> str | None:
    if value is None or value in {0, "0", ""}:
        return None
    return identifier(value)


class StaffOSGatewayClient:
    """Client for StaffOS ``platform-gateway`` BFF and IAM endpoints."""

    def __init__(self, base_url: str | None = None, *, timeout: float = HTTP_TIMEOUT_SECONDS) -> None:
        self._fixed_base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout

    @property
    def base_url(self) -> str:
        return self._fixed_base_url or gateway_url()

    # -- transport --------------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        session_id: str,
        user_agent: str,
        params: Mapping[str, str] | None = None,
    ) -> Any:
        headers = {**session_headers(session_id, user_agent), "Accept": "application/json"}

        try:
            with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
                response = client.request(method, f"{self.base_url}{path}", params=params, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("staffos gateway unreachable on %s %s: %s", method, path, type(exc).__name__)
            raise GatewayUnavailableError(path) from None

        if response.status_code == 401:
            raise GatewaySessionExpiredError(f"{path} answered 401")
        if response.status_code == 403:
            raise GatewayRejectedError(f"{path} answered 403")
        if response.status_code != 200:
            logger.warning("staffos gateway answered %s on %s %s", response.status_code, method, path)
            raise GatewayUnavailableError(path)

        try:
            envelope = _mapping(response.json())
        except (ValueError, GatewayRejectedError):
            raise GatewayUnavailableError(path) from None

        code = envelope.get("code")
        if code == 401:
            raise GatewaySessionExpiredError(f"{path} code 401")
        if code != _SUCCESS:
            logger.info("staffos gateway refused %s with code %s", path, code)
            raise GatewayRejectedError(f"{path} code {code}")
        return envelope.get("data")

    # -- identity ---------------------------------------------------------------------------

    def verify(self, session_id: str, user_agent: str) -> VerifiedIdentity:
        """Verify ``STAFFOS_SID`` via ``GET /auth/me`` and build a ``VerifiedIdentity``."""
        data = _mapping(self._request("GET", "/auth/me", session_id, user_agent))
        user = _mapping(data.get("user"))
        tenant_id = dify_config.STAFFOS_PLATFORM_TENANT_ID
        received_tenant = user.get("tenantId")
        if tenant_id is not None and (
            type(received_tenant) not in (int, str) or str(received_tenant) != str(tenant_id)
        ):
            raise GatewayRejectedError("the session belongs to another StaffOS tenant")
        user_id = identifier(user.get("userId"))

        raw_username = user.get("username")
        if not isinstance(raw_username, str) or not raw_username.strip():
            raise GatewayRejectedError("missing username")
        username = raw_username.strip()

        raw_real_name = user.get("realName")
        display_name = raw_real_name.strip() if isinstance(raw_real_name, str) and raw_real_name.strip() else username

        raw_roles = data.get("roles") or []
        if not isinstance(raw_roles, list):
            raise GatewayRejectedError("malformed roles")
        roles = {str(role).strip() for role in raw_roles if role}

        raw_permissions = data.get("permissions") or []
        if not isinstance(raw_permissions, list):
            raise GatewayRejectedError("malformed permissions")
        permissions = {str(code).strip() for code in raw_permissions if code}

        raw_products = data.get("products") or []
        if not isinstance(raw_products, list):
            raise GatewayRejectedError("malformed products")

        super_admin = bool(data.get("superAdmin")) or _SUPER_ADMIN_ROLE in roles
        pkey = product_key()
        has_product = super_admin or any(
            isinstance(item, dict) and str(item.get("productKey") or "").strip() == pkey for item in raw_products
        )
        has_product_perm = any(code.startswith(f"{pkey}:") for code in permissions)
        if not (has_product or has_product_perm):
            raise GatewayRejectedError(f"this user has no access to product {pkey}")

        function_codes = set(permissions)
        if pkey != "agentstudio":
            prefix = f"{pkey}:"
            for code in permissions:
                if code.startswith(prefix):
                    function_codes.add("agentstudio:" + code.removeprefix(prefix))
        if super_admin:
            function_codes.update(_ALL_SUPER_ADMIN_CODES)

        org_ids: set[str] = set()
        primary_org_id = _optional_id(user.get("primaryOrgId"))
        if primary_org_id is not None:
            org_ids.add(primary_org_id)

        org_styles = self._resolve_org_styles(
            session_id=session_id,
            user_agent=user_agent,
            user_id=user_id,
            org_ids=org_ids,
            can_read_orgs=super_admin or "iam:org:list" in permissions,
            can_read_users=super_admin or "iam:user:list" in permissions,
        )

        return VerifiedIdentity(
            external_user_id=user_id,
            user_name=username,
            display_name=display_name,
            org_ids=frozenset(org_ids),
            org_styles=frozenset(org_styles),
            function_codes=frozenset(function_codes),
            expires_at=None,
        )

    def _resolve_org_styles(
        self,
        *,
        session_id: str,
        user_agent: str,
        user_id: str,
        org_ids: set[str],
        can_read_orgs: bool,
        can_read_users: bool,
    ) -> set[str]:
        """Resolve dot-terminated ancestor chains for the user's organizations when IAM permits it.

        Regular StaffOS members may not hold ``iam:org:list`` or ``iam:user:list``; in that case
        verification still succeeds with their primary org id so direct user and primary-org
        grants work without requiring admin privileges.
        """
        if can_read_users:
            try:
                detail = _mapping(self._request("GET", f"/api/iam/users/{user_id}", session_id, user_agent))
                raw_extra = detail.get("orgIds") or []
                if isinstance(raw_extra, list):
                    for raw_oid in raw_extra:
                        oid = _optional_id(raw_oid)
                        if oid is not None:
                            org_ids.add(oid)
            except (GatewayRejectedError, GatewayUnavailableError):
                pass

        style_by_id: dict[str, str] = {}
        if can_read_orgs and org_ids:
            with contextlib.suppress(GatewayRejectedError, GatewayUnavailableError):
                style_by_id = {org.id: org.style for org in self.my_orgs(session_id, user_agent)}

        return {style_by_id.get(oid, f"{oid}.") for oid in org_ids}

    def refresh(self, session_id: str, user_agent: str) -> VerifiedIdentity:
        """Re-verify against ``/auth/me`` (gateway performs silent OAuth2 refresh when needed)."""
        return self.verify(session_id, user_agent)

    def logout(self, session_id: str, user_agent: str) -> bool:
        """Invalidate the StaffOS BFF session in ``platform-gateway``."""
        self._request("POST", "/auth/logout", session_id, user_agent)
        return True

    # -- directory --------------------------------------------------------------------------

    def my_orgs(self, session_id: str, user_agent: str) -> list[DirectoryOrg]:
        """Organization tree from ``GET /api/iam/orgs/tree``."""
        body = self._request("GET", "/api/iam/orgs/tree", session_id, user_agent)
        if body is None:
            return []
        if not isinstance(body, list):
            raise GatewayRejectedError("malformed organization tree")

        result: dict[str, DirectoryOrg] = {}
        pending: list[tuple[object, str | None]] = [(root, None) for root in body]
        while pending:
            value, inferred_parent = pending.pop()
            row = _mapping(value)
            org_id = identifier(row.get("id"))
            if org_id in result or len(result) >= MAX_ORGS:
                raise GatewayRejectedError("organization tree too large or cyclic")

            status = row.get("status")
            if status is not None and status == 0:
                continue

            raw_name = row.get("orgName") or row.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else org_id
            parent_id = inferred_parent if inferred_parent is not None else _optional_id(row.get("parentId"))
            style = org_path_to_style(row.get("orgPath"), org_id)

            result[org_id] = DirectoryOrg(
                id=org_id,
                name=name,
                style=style,
                parent_id=parent_id,
            )
            children = row.get("children") or []
            if not isinstance(children, list):
                raise GatewayRejectedError("malformed organization tree")
            pending.extend((child, org_id) for child in children)

        return sorted(result.values(), key=lambda org: org.style)

    def users(
        self,
        session_id: str,
        user_agent: str,
        *,
        keyword: str | None = None,
        ids: list[str] | None = None,
        limit: int = 20,
    ) -> list[DirectoryUser]:
        return self.user_page(session_id, user_agent, keyword=keyword, ids=ids, limit=limit)[0]

    def user_page(
        self,
        session_id: str,
        user_agent: str,
        *,
        keyword: str | None = None,
        ids: list[str] | None = None,
        start: int = 0,
        limit: int = 20,
    ) -> tuple[list[DirectoryUser], int]:
        """Browse or resolve active users from ``GET /api/iam/users``."""
        style_by_id: dict[str, str] = {}
        with contextlib.suppress(GatewayRejectedError):
            style_by_id = {org.id: org.style for org in self.my_orgs(session_id, user_agent)}

        if ids:
            resolved: list[DirectoryUser] = []
            for raw_uid in ids[:MAX_USERS]:
                uid = identifier(raw_uid)
                try:
                    row = _mapping(self._request("GET", f"/api/iam/users/{uid}", session_id, user_agent))
                except GatewaySessionExpiredError:
                    raise
                except GatewayRejectedError:
                    continue
                if row.get("status") not in (None, 1):
                    continue
                resolved.append(self._to_directory_user(row, style_by_id))
            return resolved, len(resolved)

        safe_size = min(max(limit, 1), MAX_USERS)
        page_num = (max(start, 0) // safe_size) + 1
        params: dict[str, str] = {
            "status": "1",
            "page": str(page_num),
            "size": str(safe_size),
        }
        if keyword:
            params["keyword"] = keyword

        data = _mapping(self._request("GET", "/api/iam/users", session_id, user_agent, params))
        items = data.get("items")
        if not isinstance(items, list) or len(items) > MAX_USERS:
            raise GatewayRejectedError("malformed user page")
        reported = data.get("total")
        total = reported if isinstance(reported, int) and not isinstance(reported, bool) and reported >= 0 else None

        users = [self._to_directory_user(_mapping(item), style_by_id) for item in items]
        return users, (max(start, 0) + len(users) if total is None else total)

    @staticmethod
    def _to_directory_user(row: Mapping[str, Any], style_by_id: Mapping[str, str]) -> DirectoryUser:
        user_id = identifier(row.get("id"))
        user_name = row.get("username") if isinstance(row.get("username"), str) else ""
        real_name = row.get("realName") if isinstance(row.get("realName"), str) else ""

        org_ids: set[str] = set()
        primary = _optional_id(row.get("primaryOrgId"))
        if primary is not None:
            org_ids.add(primary)
        raw_extra = row.get("orgIds") or []
        if isinstance(raw_extra, list):
            for raw_oid in raw_extra:
                oid = _optional_id(raw_oid)
                if oid is not None:
                    org_ids.add(oid)

        styles = {style_by_id.get(oid, f"{oid}.") for oid in org_ids}
        return DirectoryUser(
            id=user_id,
            name=real_name.strip() or user_name.strip() or user_id,
            user_name=user_name.strip(),
            org_styles=frozenset(styles),
        )
