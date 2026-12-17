"""The only code that talks to SkillHub.

SkillHub 请求复用已验证的 StaffOS Platform BFF 会话。技能服务的路由需要校验该会话，
并按登录用户的权限返回结果。对象存储跳转不携带门户 Cookie。

Read endpoints come from two of SkillHub's API sets, each for what it does best: the portal API
(``/api/web/skills``) for search and detail, which carry display names, Chinese summaries and
counts; the CLI API (``/api/cli/v1/skills``) for resolve, download and ``check-updates``, which
are built for machines and are the ones whose contract SkillHub documents for integrators.

SkillHub answers ``{code, msg, data}`` with ``code == 0`` on success, and errors with a 4xx/5xx
status and the same envelope. Nothing here retries: every call is on a person's request, and a
retry belongs to them.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote, urljoin

import httpx

from staffos.platform import session_headers
from staffos.portal_access.identity import GatewayCredentials

from . import HTTP_TIMEOUT_SECONDS, market_url

logger = logging.getLogger(__name__)

_SUCCESS = 0
# The largest SKILL.md shown in a detail view. Bigger ones are cut, never refused.
MAX_PREVIEW_BYTES = 256 * 1024


class SkillHubError(Exception):
    """SkillHub refused or failed a call. ``status`` is what the console endpoint answers."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _segment(value: str) -> str:
    # Namespaces and slugs may be Chinese; every one is a single path segment.
    return quote(value, safe="")


def _skill_path(prefix: str, namespace: str, slug: str) -> str:
    return f"{prefix}/{_segment(namespace)}/{_segment(slug)}"


class SkillHubClient:
    def __init__(self, base_url: str | None = None, *, timeout: float = HTTP_TIMEOUT_SECONDS) -> None:
        # 使用最新的部署配置，测试可为单个客户端注入固定地址。
        self._fixed_base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout

    @property
    def base_url(self) -> str:
        return self._fixed_base_url or market_url()

    # -- transport --------------------------------------------------------------------------

    @staticmethod
    def _headers(credentials: GatewayCredentials) -> dict[str, str]:
        return session_headers(credentials.session_id, credentials.user_agent)

    def _send(
        self,
        method: str,
        path: str,
        credentials: GatewayCredentials,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> httpx.Response:
        headers = {**self._headers(credentials), "Accept": "application/json"}
        try:
            with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
                return client.request(method, f"{self.base_url}{path}", params=params, json=json, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("skill market unreachable on %s: %s", path, type(exc).__name__)
            raise SkillHubError("skill_market_unavailable", "The skill market is not reachable.", 503) from None

    def _data(self, response: httpx.Response, path: str) -> Any:
        try:
            envelope = response.json()
        except ValueError:
            envelope = None
        if not isinstance(envelope, Mapping):
            envelope = {}
        raise_for_status(response.status_code, envelope, path)
        code = envelope.get("code")
        if code != _SUCCESS:
            message = envelope.get("msg") or envelope.get("message") or "The skill market refused."
            raise SkillHubError("skill_market_error", str(message), 502)
        return envelope.get("data")

    def _get(self, path: str, credentials: GatewayCredentials, params: Mapping[str, Any] | None = None) -> Any:
        return self._data(self._send("GET", path, credentials, params=params), path)

    # -- reads ------------------------------------------------------------------------------

    def search(
        self, credentials: GatewayCredentials, *, q: str, namespace: str | None, page: int, size: int
    ) -> Mapping[str, Any]:
        params: dict[str, Any] = {"page": page, "size": size, "sort": "relevance" if q else "newest"}
        if q:
            params["q"] = q
        if namespace:
            params["namespace"] = namespace
        data = self._get("/api/web/skills", credentials, params)
        return data if isinstance(data, Mapping) else {"items": [], "total": 0, "page": page, "size": size}

    def detail(self, credentials: GatewayCredentials, namespace: str, slug: str) -> Mapping[str, Any]:
        data = self._get(_skill_path("/api/web/skills", namespace, slug), credentials)
        if not isinstance(data, Mapping):
            raise SkillHubError("skill_market_error", "The skill market answered without the skill.", 502)
        return data

    def versions(self, credentials: GatewayCredentials, namespace: str, slug: str) -> list[Mapping[str, Any]]:
        path = f"{_skill_path('/api/web/skills', namespace, slug)}/versions"
        data = self._get(path, credentials, {"page": 0, "size": 50})
        items = data.get("items") if isinstance(data, Mapping) else None
        return [item for item in items or [] if isinstance(item, Mapping)]

    def file_text(self, credentials: GatewayCredentials, namespace: str, slug: str, version: str, path: str) -> str:
        """One file of a version, as text, cut at ``MAX_PREVIEW_BYTES``."""
        url_path = f"{_skill_path('/api/web/skills', namespace, slug)}/versions/{_segment(version)}/file"
        response = self._send("GET", url_path, credentials, params={"path": path})
        if response.status_code != 200 or _is_envelope(response):
            self._data(response, url_path)
        return response.content[:MAX_PREVIEW_BYTES].decode("utf-8", errors="replace")

    def resolve(
        self, credentials: GatewayCredentials, namespace: str, slug: str, version: str | None
    ) -> Mapping[str, Any]:
        path = f"{_skill_path('/api/cli/v1/skills', namespace, slug)}/resolve"
        data = self._get(path, credentials, {"version": version} if version else None)
        if not isinstance(data, Mapping) or not data.get("version") or not data.get("fingerprint"):
            raise SkillHubError("skill_market_error", "The skill market resolved no version.", 502)
        return data

    def check_updates(
        self, credentials: GatewayCredentials, installed: Sequence[Mapping[str, str]]
    ) -> list[Mapping[str, Any]]:
        path = "/api/cli/v1/skills/check-updates"
        data = self._data(self._send("POST", path, credentials, json={"skills": list(installed)}), path)
        results = data.get("results") if isinstance(data, Mapping) else None
        return [item for item in results or [] if isinstance(item, Mapping)]

    # -- download ---------------------------------------------------------------------------

    def download(
        self, credentials: GatewayCredentials, namespace: str, slug: str, version: str, *, max_bytes: int
    ) -> bytes:
        """The package of one version, at most ``max_bytes`` long.

        SkillHub on object storage over HTTPS answers 302 to a presigned URL. That one is followed,
        once and without the session: the URL carries its own authorization, and the session is
        not the object store's to see.
        """
        path = f"{_skill_path('/api/cli/v1/skills', namespace, slug)}/versions/{_segment(version)}/download"
        url = f"{self.base_url}{path}"
        headers = self._headers(credentials)
        try:
            with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
                for _hop in range(2):
                    with client.stream("GET", url, headers=headers) as response:
                        location = response.headers.get("location")
                        if response.status_code in (301, 302, 303, 307, 308) and location:
                            if _hop == 0:
                                url, headers = urljoin(url, location), {}
                                continue
                            break
                        if response.status_code != 200 or _is_envelope(response):
                            response.read()
                            self._data(response, path)
                        return _read_bounded(response, max_bytes)
        except httpx.HTTPError as exc:
            logger.warning("skill market download failed on %s: %s", path, type(exc).__name__)
            raise SkillHubError("skill_market_unavailable", "The skill market is not reachable.", 503) from None
        raise SkillHubError("skill_market_error", "The skill market redirected the download more than once.", 502)


def _is_envelope(response: httpx.Response) -> bool:
    """A JSON answer where a file was asked for: an error, possibly the gateway's own."""
    return "json" in response.headers.get("content-type", "")


def _read_bounded(response: httpx.Response, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise SkillHubError("archive_too_large", "The skill package exceeds the upload size limit.", 413)
        chunks.append(chunk)
    return b"".join(chunks)


def raise_for_status(status: int, envelope: Mapping[str, Any], path: str) -> None:
    """Turn a non-2xx answer into the error the console sees.

    A refused session is a 403 here, not a 401: the console reads a 401 as "signed out of this
    console", refreshes its own token and asks again, which would go round forever for a session
    SkillHub does not accept.
    """
    if 200 <= status < 300:
        return
    message = str(envelope.get("msg") or "")
    if status == 401:
        raise SkillHubError("skill_market_session_refused", "The skill market did not accept the portal session.", 403)
    if status == 403:
        raise SkillHubError("skill_market_forbidden", message or "The skill market denied this.", 403)
    if status == 404:
        raise SkillHubError("skill_market_not_found", message or "Not found in the skill market.", 404)
    if status == 429:
        raise SkillHubError(
            "skill_market_rate_limited", "Too many requests to the skill market. Try again shortly.", 429
        )
    if 400 <= status < 500:
        raise SkillHubError("skill_market_rejected", message or "The skill market rejected the request.", 400)
    logger.warning("skill market answered %s on %s", status, path)
    raise SkillHubError("skill_market_unavailable", "The skill market is not available.", 503)
