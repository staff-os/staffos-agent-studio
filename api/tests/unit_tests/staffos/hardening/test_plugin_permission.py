"""Plugin installs default to owners and admins: the row is written once and never overwritten."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import Blueprint, Flask
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from configs.staffos import StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig
from models.account import TenantPluginDebugPermission, TenantPluginInstallPermission, TenantPluginPermission
from staffos.hardening import plugin_permission

TENANT = str(uuid4())


def _row(session: Session, tenant_id: str = TENANT) -> TenantPluginPermission | None:
    return session.scalar(select(TenantPluginPermission).where(TenantPluginPermission.tenant_id == tenant_id))


@pytest.fixture(autouse=True)
def _fresh_process() -> Iterator[None]:
    plugin_permission._settled.clear()
    yield
    plugin_permission._settled.clear()


class TestEnsureEnterpriseDefault:
    def test_a_workspace_without_a_choice_gets_admins_and_nobody(
        self, sqlite_session_factory: sessionmaker[Session], sqlite_session: Session
    ):
        assert plugin_permission.ensure_enterprise_default(sqlite_session_factory, TENANT) is True

        row = _row(sqlite_session)
        assert row is not None
        assert row.install_permission == TenantPluginInstallPermission.ADMINS
        assert row.debug_permission == TenantPluginDebugPermission.NOBODY

    def test_a_saved_choice_is_never_overwritten(
        self, sqlite_session_factory: sessionmaker[Session], sqlite_session: Session
    ):
        sqlite_session.add(
            TenantPluginPermission(
                tenant_id=TENANT,
                install_permission=TenantPluginInstallPermission.EVERYONE,
                debug_permission=TenantPluginDebugPermission.EVERYONE,
            )
        )
        sqlite_session.commit()

        assert plugin_permission.ensure_enterprise_default(sqlite_session_factory, TENANT) is False

        sqlite_session.expire_all()
        row = _row(sqlite_session)
        assert row is not None
        assert row.install_permission == TenantPluginInstallPermission.EVERYONE

    def test_a_second_call_writes_nothing(self, sqlite_session_factory: sessionmaker[Session]):
        assert plugin_permission.ensure_enterprise_default(sqlite_session_factory, TENANT) is True
        assert plugin_permission.ensure_enterprise_default(sqlite_session_factory, TENANT) is False


class TestBeforeRequest:
    @pytest.fixture
    def app(self) -> Flask:
        app = Flask(__name__)
        console = Blueprint("console", __name__, url_prefix="/console/api")

        @console.route("/workspaces/current/plugin/upload/pkg", methods=["POST"])
        def upload() -> str:
            return "ok"

        @console.route("/apps")
        def apps() -> str:
            return "ok"

        other = Blueprint("web", __name__, url_prefix="/api")

        @other.route("/workspaces/current/plugin/upload/pkg", methods=["POST"])
        def lookalike() -> str:
            return "ok"

        app.register_blueprint(console)
        app.register_blueprint(other)
        return app

    @pytest.fixture
    def signed_in(self, monkeypatch: pytest.MonkeyPatch) -> Callable[[str | None], None]:
        def sign_in(tenant_id: str | None) -> None:
            account = SimpleNamespace(id=str(uuid4())) if tenant_id else None
            monkeypatch.setattr(plugin_permission, "current_account_with_tenant_optional", lambda: (account, tenant_id))

        return sign_in

    def _call(self, app: Flask, path: str, method: str = "POST") -> None:
        with app.test_request_context(path, method=method):
            plugin_permission.before_request()

    def test_the_first_plugin_request_writes_the_default(
        self,
        app: Flask,
        signed_in: Callable[[str | None], None],
        config_overrides: Callable[..., None],
        sqlite_session: Session,
    ):
        config_overrides(STAFFOS_PLUGIN_PERMISSION_HARDENED=True)
        signed_in(TENANT)

        self._call(app, "/console/api/workspaces/current/plugin/upload/pkg")

        row = _row(sqlite_session)
        assert row is not None
        assert row.install_permission == TenantPluginInstallPermission.ADMINS
        assert TENANT in plugin_permission._settled

    @pytest.mark.parametrize(
        ("path", "method"),
        [
            ("/console/api/apps", "GET"),
            # Same path on another blueprint: the marker alone is not enough.
            ("/api/workspaces/current/plugin/upload/pkg", "POST"),
        ],
    )
    def test_other_routes_are_left_alone(
        self,
        app: Flask,
        signed_in: Callable[[str | None], None],
        config_overrides: Callable[..., None],
        sqlite_session: Session,
        path: str,
        method: str,
    ):
        config_overrides(STAFFOS_PLUGIN_PERMISSION_HARDENED=True)
        signed_in(TENANT)

        self._call(app, path, method)

        assert _row(sqlite_session) is None

    def test_nothing_happens_while_switched_off(
        self,
        app: Flask,
        signed_in: Callable[[str | None], None],
        config_overrides: Callable[..., None],
        sqlite_session: Session,
    ):
        config_overrides(STAFFOS_PLUGIN_PERMISSION_HARDENED=False)
        signed_in(TENANT)

        self._call(app, "/console/api/workspaces/current/plugin/upload/pkg")

        assert _row(sqlite_session) is None

    def test_a_request_without_an_account_is_left_to_the_route(
        self,
        app: Flask,
        signed_in: Callable[[str | None], None],
        config_overrides: Callable[..., None],
        sqlite_session: Session,
    ):
        config_overrides(STAFFOS_PLUGIN_PERMISSION_HARDENED=True)
        signed_in(None)

        self._call(app, "/console/api/workspaces/current/plugin/upload/pkg")

        assert _row(sqlite_session) is None


class TestSwitch:
    class _Config(StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig):
        pass

    @pytest.mark.parametrize(("mode", "expected"), [(True, True), (False, False)])
    def test_unset_follows_the_enterprise_mode(self, monkeypatch: pytest.MonkeyPatch, mode: bool, expected: bool):
        monkeypatch.delenv("STAFFOS_PLUGIN_PERMISSION_HARDENED", raising=False)
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", str(mode).lower())
        assert self._Config().STAFFOS_PLUGIN_PERMISSION_HARDENED is expected

    def test_an_explicit_value_wins_over_the_mode(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", "true")
        monkeypatch.setenv("STAFFOS_PLUGIN_PERMISSION_HARDENED", "false")
        assert self._Config().STAFFOS_PLUGIN_PERMISSION_HARDENED is False

    def test_blank_reads_as_unset(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", "true")
        monkeypatch.setenv("STAFFOS_PLUGIN_PERMISSION_HARDENED", "")
        assert self._Config().STAFFOS_PLUGIN_PERMISSION_HARDENED is True
