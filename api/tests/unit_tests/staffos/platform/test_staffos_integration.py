"""Unit tests for StaffOS Platform SSO, IAM directory, manifest, and Nacos integration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
import yaml
from flask import Flask
from pydantic import ValidationError

from configs import dify_config
from configs.staffos import StaffOSPlatformConfig
from controllers.staffos_sso import oauth2
from services.system_feature_service import SystemFeatureService
from staffos import portal_access
from staffos.platform.gateway import StaffOSGatewayClient, org_path_to_style
from staffos.platform.manifest import MANIFEST_PATH, manifest_sha256, render_manifest_yaml, staffos_manifest_bp
from staffos.platform.nacos import NacosRegistrar, NacosRegistrationConfig
from staffos.portal_access import identity as identities
from staffos.portal_access.gateway import (
    GatewayRejectedError,
    GatewaySessionExpiredError,
    GatewayUnavailableError,
)
from staffos.portal_access.policy import AGENT_FUNCTION_CODES, CREATE_FUNCTION_CODE, WORKSPACE_ADMIN_FUNCTION_CODE


class _FakeResponse:
    def __init__(self, status_code: int, body: object = None) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> object:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _FakeHttpClient:
    def __init__(self, responder):
        self._responder = responder

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def request(self, method: str, url: str, params=None, headers=None):
        return self._responder(method, url, params=params, headers=headers)

    def post(self, url: str, params=None, data=None, headers=None):
        return self._responder("POST", url, params=params, data=data, headers=headers)

    def put(self, url: str, params=None, headers=None):
        return self._responder("PUT", url, params=params, headers=headers)

    def delete(self, url: str, params=None, headers=None):
        return self._responder("DELETE", url, params=params, headers=headers)


# -- configuration --------------------------------------------------------------------------


class TestStaffosConfig:
    def test_defaults_are_safe_and_disabled(self):
        cfg = StaffOSPlatformConfig(_env_file=None)
        assert cfg.STAFFOS_PLATFORM_ENABLED is False
        assert cfg.STAFFOS_PLATFORM_GATEWAY_URL == "http://platform-gateway:20000"
        assert cfg.STAFFOS_PLATFORM_PRODUCT_KEY == "agentstudio"
        assert cfg.STAFFOS_PLATFORM_SESSION_COOKIE_NAME == "STAFFOS_SID"
        assert cfg.STAFFOS_PLATFORM_PORTAL_LOGIN_URL == "/auth/login"

    @pytest.mark.parametrize("url", ["/auth/login", "https://portal.example.cn/auth/login", ""])
    def test_portal_login_url_accepts_relative_and_absolute(self, url: str):
        cfg = StaffOSPlatformConfig(_env_file=None, STAFFOS_PLATFORM_PORTAL_LOGIN_URL=url)
        actual = cfg.STAFFOS_PLATFORM_PORTAL_LOGIN_URL
        assert actual == url

    @pytest.mark.parametrize("bad_url", ["//evil.example/login", "javascript:alert(1)", "http://user:pass@host/login"])
    def test_portal_login_url_rejects_unsafe_values(self, bad_url: str):
        with pytest.raises(ValidationError):
            StaffOSPlatformConfig(_env_file=None, STAFFOS_PLATFORM_PORTAL_LOGIN_URL=bad_url)

    def test_rejects_invalid_product_key_and_semver(self):
        with pytest.raises(ValidationError):
            StaffOSPlatformConfig(_env_file=None, STAFFOS_PLATFORM_PRODUCT_KEY="Bad Key")
        with pytest.raises(ValidationError):
            StaffOSPlatformConfig(_env_file=None, STAFFOS_PLATFORM_PRODUCT_VERSION="v1")


# -- org_path_to_style & gateway client -----------------------------------------------------


class TestStaffOSGatewayClient:
    def test_org_path_to_style_converts_slash_path(self):
        assert org_path_to_style("/1/100/105/", "105") == "1.100.105."
        assert org_path_to_style("/1/", "1") == "1."
        assert org_path_to_style(None, "42") == "42."

    def test_org_path_to_style_rejects_mismatched_tail(self):
        with pytest.raises(GatewayRejectedError):
            org_path_to_style("/1/100/", "999")

    def test_verify_super_admin_resolves_all_codes_and_org_ancestors(self, monkeypatch: pytest.MonkeyPatch):
        calls: list[tuple[str, str, dict[str, str]]] = []

        def responder(method: str, url: str, headers=None, **_kwargs):
            calls.append((method, url, dict(headers or {})))
            if url.endswith("/auth/me"):
                return _FakeResponse(
                    200,
                    {
                        "code": 200,
                        "message": "ok",
                        "data": {
                            "user": {
                                "userId": 2001,
                                "tenantId": 0,
                                "username": "admin",
                                "realName": "平台超级管理员",
                                "primaryOrgId": 100,
                            },
                            "roles": ["ROLE_SUPER_ADMIN"],
                            "superAdmin": True,
                            "permissions": ["iam:org:list", "iam:user:list"],
                            "products": [{"productKey": "agentstudio"}],
                        },
                    },
                )
            if url.endswith("/api/iam/users/2001"):
                return _FakeResponse(200, {"code": 200, "data": {"id": 2001, "orgIds": [100, 200]}})
            if url.endswith("/api/iam/orgs/tree"):
                return _FakeResponse(
                    200,
                    {
                        "code": 200,
                        "data": [
                            {
                                "id": 1,
                                "parentId": 0,
                                "orgName": "总部",
                                "orgPath": "/1/",
                                "status": 1,
                                "children": [
                                    {"id": 100, "parentId": 1, "orgName": "研发部", "orgPath": "/1/100/", "status": 1},
                                    {"id": 200, "parentId": 1, "orgName": "安全部", "orgPath": "/1/200/", "status": 1},
                                ],
                            }
                        ],
                    },
                )
            raise AssertionError(f"unexpected {method} {url}")

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        client = StaffOSGatewayClient("http://platform-gateway:20000")
        ident = client.verify("sid-123", "TestUA/1")

        assert ident.external_user_id == "2001"
        assert ident.user_name == "admin"
        assert ident.display_name == "平台超级管理员"
        assert ident.org_ids == frozenset({"100", "200"})
        assert ident.org_styles == frozenset({"1.100.", "1.200."})
        assert ident.org_ancestor_ids == frozenset({"1", "100", "200"})
        assert WORKSPACE_ADMIN_FUNCTION_CODE in ident.function_codes
        assert CREATE_FUNCTION_CODE in ident.function_codes
        assert set(AGENT_FUNCTION_CODES.values()).issubset(ident.function_codes)
        assert calls[0][2]["Cookie"] == "STAFFOS_SID=sid-123"

    def test_verify_regular_member_without_iam_list_degrades_gracefully(self, monkeypatch: pytest.MonkeyPatch):
        def responder(_method: str, url: str, **_kwargs):
            assert url.endswith("/auth/me")
            return _FakeResponse(
                200,
                {
                    "code": 200,
                    "data": {
                        "user": {
                            "userId": 3005,
                            "username": "alice",
                            "realName": "爱丽丝",
                            "primaryOrgId": 100,
                        },
                        "roles": ["agentstudio:role:viewer"],
                        "superAdmin": False,
                        "permissions": ["agentstudio:overview", "agentstudio:agent:read"],
                        "products": [{"productKey": "agentstudio"}],
                    },
                },
            )

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        ident = StaffOSGatewayClient("http://platform-gateway:20000").verify("sid-alice", "")

        assert ident.external_user_id == "3005"
        assert ident.org_ids == frozenset({"100"})
        assert ident.org_styles == frozenset({"100."})
        assert WORKSPACE_ADMIN_FUNCTION_CODE not in ident.function_codes
        assert "agentstudio:agent:read" in ident.function_codes

    def test_verify_rejects_user_without_product_access(self, monkeypatch: pytest.MonkeyPatch):
        def responder(*_args, **_kwargs):
            return _FakeResponse(
                200,
                {
                    "code": 200,
                    "data": {
                        "user": {"userId": 3006, "username": "bob", "realName": "Bob"},
                        "roles": ["dataclassify_operator"],
                        "superAdmin": False,
                        "permissions": ["dataclassify:overview"],
                        "products": [{"productKey": "dataclassify"}],
                    },
                },
            )

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        with pytest.raises(GatewayRejectedError, match="no access to product"):
            StaffOSGatewayClient("http://platform-gateway:20000").verify("sid-bob", "")

    @pytest.mark.parametrize(("tenant_id", "allowed"), [(0, True), ("0", True), (1, False), (None, False)])
    def test_verify_keeps_the_configured_iam_tenant(self, monkeypatch: pytest.MonkeyPatch, tenant_id, allowed):
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_TENANT_ID", 0)
        payload = {
            "code": 200,
            "data": {
                "user": {"userId": 3001, "username": "member", "tenantId": tenant_id},
                "products": [{"productKey": "agentstudio"}],
            },
        }
        monkeypatch.setattr(
            httpx, "Client", lambda **_kw: _FakeHttpClient(lambda *_a, **_k: _FakeResponse(200, payload))
        )
        client = StaffOSGatewayClient("http://platform-gateway:20000")
        if allowed:
            assert client.verify("sid-3001", "").external_user_id == "3001"
        else:
            with pytest.raises(GatewayRejectedError, match="another StaffOS tenant"):
                client.verify("sid-3001", "")

    def test_verify_normalizes_custom_product_key_permissions(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_PRODUCT_KEY", "myai")

        def responder(*_args, **_kwargs):
            return _FakeResponse(
                200,
                {
                    "code": 200,
                    "data": {
                        "user": {"userId": 3007, "username": "carol", "realName": "Carol"},
                        "roles": [],
                        "superAdmin": False,
                        "permissions": ["myai:agent:read", "myai:workspace:admin"],
                        "products": [{"productKey": "myai"}],
                    },
                },
            )

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        ident = StaffOSGatewayClient("http://platform-gateway:20000").verify("sid-carol", "")
        assert "agentstudio:agent:read" in ident.function_codes
        assert WORKSPACE_ADMIN_FUNCTION_CODE in ident.function_codes

    def test_verify_maps_401_to_session_expired_and_network_error_to_unavailable(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(
            httpx, "Client", lambda **_kw: _FakeHttpClient(lambda *_a, **_k: _FakeResponse(401, {"code": 401}))
        )
        with pytest.raises(GatewaySessionExpiredError):
            StaffOSGatewayClient("http://platform-gateway:20000").verify("expired", "")

        def boom(*_a, **_k):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(boom))
        with pytest.raises(GatewayUnavailableError):
            StaffOSGatewayClient("http://platform-gateway:20000").verify("any", "")

    def test_logout_posts_auth_logout(self, monkeypatch: pytest.MonkeyPatch):
        seen: list[tuple[str, str]] = []

        def responder(method: str, url: str, **_kwargs):
            seen.append((method, url))
            return _FakeResponse(200, {"code": 200, "data": {"logoutUrl": "/logout"}})

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        assert StaffOSGatewayClient("http://platform-gateway:20000").logout("sid-1", "") is True
        assert seen == [("POST", "http://platform-gateway:20000/auth/logout")]

    def test_directory_orgs_and_users(self, monkeypatch: pytest.MonkeyPatch):
        def responder(method: str, url: str, params=None, **_kwargs):
            if url.endswith("/api/iam/orgs/tree"):
                return _FakeResponse(
                    200,
                    {
                        "code": 200,
                        "data": [
                            {
                                "id": 1,
                                "parentId": 0,
                                "orgName": "总部",
                                "orgPath": "/1/",
                                "status": 1,
                                "children": [
                                    {"id": 10, "parentId": 1, "orgName": "AI中心", "orgPath": "/1/10/", "status": 1},
                                    {"id": 11, "parentId": 1, "orgName": "已停用", "orgPath": "/1/11/", "status": 0},
                                ],
                            }
                        ],
                    },
                )
            if url.endswith("/api/iam/users"):
                assert params["page"] == "2"
                assert params["size"] == "10"
                assert params["keyword"] == "alice"
                return _FakeResponse(
                    200,
                    {
                        "code": 200,
                        "data": {
                            "items": [
                                {"id": 501, "username": "alice", "realName": "爱丽丝", "primaryOrgId": 10, "status": 1}
                            ],
                            "total": 11,
                        },
                    },
                )
            if url.endswith("/api/iam/users/501"):
                return _FakeResponse(
                    200,
                    {
                        "code": 200,
                        "data": {
                            "id": 501,
                            "username": "alice",
                            "realName": "爱丽丝",
                            "primaryOrgId": 10,
                            "orgIds": [10],
                            "status": 1,
                        },
                    },
                )
            raise AssertionError(f"unexpected {method} {url}")

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        client = StaffOSGatewayClient("http://platform-gateway:20000")

        orgs = client.my_orgs("sid-1", "")
        assert [(o.id, o.name, o.style, o.parent_id) for o in orgs] == [
            ("1", "总部", "1.", None),
            ("10", "AI中心", "1.10.", "1"),
        ]

        users, total = client.user_page("sid-1", "", keyword="alice", start=10, limit=10)
        assert total == 11
        assert len(users) == 1
        assert users[0].id == "501"
        assert users[0].org_styles == frozenset({"1.10."})

        by_id = client.users("sid-1", "", ids=["501"])
        assert [u.id for u in by_id] == ["501"]
        assert by_id[0].org_styles == frozenset({"1.10."})


# -- manifest & nacos -----------------------------------------------------------------------


class TestStaffosManifestAndNacos:
    def test_manifest_yaml_and_endpoint_headers(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_PRODUCT_KEY", "agentstudio")
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_FRONTEND_URI", "http://agentstudio-nginx:80")
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_BACKEND_URI", "")
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_NACOS_ENABLED", True)
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_NACOS_SERVICE_NAME", "agentstudio-api")

        raw = render_manifest_yaml()
        parsed = yaml.safe_load(raw)
        assert parsed["schemaVersion"] == "1.0"
        assert parsed["product"]["key"] == "agentstudio"
        assert parsed["product"]["embedMode"] == "iframe-sdk"
        assert parsed["routing"]["frontend"]["mountPath"] == "/apps/agentstudio"
        assert parsed["routing"]["frontend"]["uri"] == "http://agentstudio-nginx:80"
        assert parsed["routing"]["backend"]["mountPath"] == "/api/agentstudio"
        assert parsed["routing"]["backend"]["stripPrefix"] == 2
        assert parsed["routing"]["backend"]["uri"] == "lb://agentstudio-api"

        # Every permission must omit url so gateway coarse RBAC does not block console API routes.
        for menu in parsed["menus"]:
            for perm in menu.get("permissions", []):
                assert "url" not in perm

        app = Flask(__name__)
        app.register_blueprint(staffos_manifest_bp)
        res = app.test_client().get(MANIFEST_PATH)
        assert res.status_code == 200
        assert "application/yaml" in res.content_type
        body = res.get_data(as_text=True)
        assert res.headers["X-Manifest-Sha256"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
        assert res.headers["X-Manifest-Sha256"] == manifest_sha256(body)

    def test_nacos_registrar_auth_register_beat_and_reregister(self, monkeypatch: pytest.MonkeyPatch):
        events: list[tuple[str, str, dict[str, object]]] = []
        beat_calls = {"count": 0}

        def responder(method: str, url: str, params=None, data=None, **_kwargs):
            events.append((method, url, dict(params or data or {})))
            if url.endswith("/nacos/v1/auth/login"):
                return _FakeResponse(200, {"accessToken": "tok-1", "tokenTtl": 18000})
            if url.endswith("/nacos/v1/ns/instance") and method == "POST":
                meta = json.loads(params["metadata"])
                assert meta["staffos.product"] == "true"
                assert meta["staffos.manifest-path"] == MANIFEST_PATH
                return _FakeResponse(200, "ok")
            if url.endswith("/nacos/v1/ns/instance/beat") and method == "PUT":
                beat_calls["count"] += 1
                if beat_calls["count"] == 1:
                    return _FakeResponse(200, {"code": 20404})
                return _FakeResponse(200, {"code": 10200})
            if url.endswith("/nacos/v1/ns/instance") and method == "DELETE":
                return _FakeResponse(200, "ok")
            raise AssertionError(f"unexpected {method} {url}")

        monkeypatch.setattr(httpx, "Client", lambda **_kw: _FakeHttpClient(responder))
        registrar = NacosRegistrar(
            NacosRegistrationConfig(
                server_addr="nacos:8848",
                namespace="",
                group="DEFAULT_GROUP",
                username="nacos",
                password="secret",
                service_name="agentstudio-api",
                ip="172.20.0.10",
                port=5001,
                metadata={"staffos.product": "true", "staffos.manifest-path": MANIFEST_PATH},
            )
        )
        assert registrar.register_once() is True
        # First beat returns 20404 -> automatically re-registers.
        assert registrar.send_beat() is True
        assert registrar.send_beat() is True
        registrar.deregister()
        methods = [e[0] for e in events]
        assert methods == ["POST", "POST", "PUT", "POST", "PUT", "DELETE"]


# -- provider wiring & SSO redirect ---------------------------------------------------------


class TestStaffosProviderWiring:
    def test_provider_helpers_and_system_features_and_redirect_page(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_ENABLED", True)
        monkeypatch.setattr(dify_config, "STAFFOS_PLATFORM_PORTAL_LOGIN_URL", "/auth/login")
        monkeypatch.setattr(dify_config, "CONSOLE_WEB_URL", "http://gateway:20000/apps/agentstudio")

        assert portal_access.enabled() is True
        assert portal_access.provider() == "staffos"
        assert portal_access.session_cookie_name() == "STAFFOS_SID"
        assert portal_access.portal_login_url() == "/auth/login"

        # System features enforce SSO just like portal-access.
        features = SystemFeatureService.get_public_system_features()
        assert features.sso_enforced_for_signin is True
        assert features.enable_email_password_login is False
        assert features.is_allow_register is False

        # Candidates extract STAFFOS_SID even without User-Agent.
        app = Flask(__name__, template_folder=str(Path(oauth2.__file__).parents[2] / "templates"))
        with app.test_request_context("/console/api/apps", headers={"Cookie": "STAFFOS_SID=sid-99"}):
            from flask import request

            cands = identities.candidates_from(request)
            assert len(cands) == 1
            assert cands[0].session_id == "sid-99"

        # Missing STAFFOS_SID renders the StaffOS bridge redirect page emitting SESSION_EXPIRED.
        with app.test_request_context(
            f"{oauth2.CALLBACK_PATH}?state=abc",
            headers={"Cookie": "user-oauth2-state=abc"},
        ):
            response = oauth2.PortalAccessCallback().get()
            assert response.status_code == 200
            html = response.get_data(as_text=True)
            assert "staffos-platform-portal-v1" in html
            assert "SESSION_EXPIRED" in html
            assert '"/auth/login"' in html
