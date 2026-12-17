"""Local administrators: who may still sign in with a password while portal-access is on. What the
per-request guard does with them is in test_guard."""

from __future__ import annotations

import base64
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from flask import Flask
from sqlalchemy.orm import Session

from controllers.console import wraps
from controllers.console.auth import login
from controllers.console.auth.error import AuthenticationFailedError
from enums import DeploymentEdition
from models import Account
from models.account import AccountIntegrate, TenantAccountRole
from services.entities.account_entities import AccountSessionTokens
from services.entities.account_login_entities import PasswordLoginCommand, PasswordLoginResult
from staffos.portal_access import local_admin, provider
from tests.unit_tests.staffos.portal_access.support import BASE_TIME, insert, join, new_id

OWNER_EMAIL = "owner@example.com"
ADMIN_EMAIL = "admin@example.com"
MEMBER_EMAIL = "member@example.com"
PORTAL_ADMIN_EMAIL = "portal-admin@example.com"


def _account(session: Session, email: str, role: TenantAccountRole, *, linked_provider: str = "") -> str:
    account_id = new_id()
    insert(
        session,
        Account,
        id=account_id,
        name=email.split("@")[0],
        email=email,
        status="active",
        last_active_at=BASE_TIME,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    join(session, account_id, role)
    if linked_provider:
        insert(
            session,
            AccountIntegrate,
            id=new_id(),
            account_id=account_id,
            provider=linked_provider,
            open_id="1001",
            encrypted_token="",
            created_at=BASE_TIME,
            updated_at=BASE_TIME,
        )
    return account_id


@pytest.fixture
def accounts(sqlite_session: Session) -> None:
    _account(sqlite_session, OWNER_EMAIL, TenantAccountRole.OWNER)
    _account(sqlite_session, ADMIN_EMAIL, TenantAccountRole.ADMIN)
    _account(sqlite_session, MEMBER_EMAIL, TenantAccountRole.EDITOR)
    _account(sqlite_session, PORTAL_ADMIN_EMAIL, TenantAccountRole.ADMIN, linked_provider=provider())
    sqlite_session.commit()


@pytest.mark.usefixtures("accounts")
class TestPasswordLoginAllowed:
    def test_with_portal_access_off_it_is_not_ours_to_decide(self, config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_PLATFORM_ENABLED=False)
        assert local_admin.password_login_allowed(MEMBER_EMAIL)
        assert local_admin.password_login_allowed("nobody@example.com")

    def test_unlinked_owners_and_admins_may(self, config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_PLATFORM_ENABLED=True)
        assert local_admin.password_login_allowed(OWNER_EMAIL)
        assert local_admin.password_login_allowed(ADMIN_EMAIL)

    def test_the_email_is_matched_the_way_the_sign_in_matches_it(self, config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_PLATFORM_ENABLED=True)
        assert local_admin.password_login_allowed("Owner@Example.com")

    def test_members_portal_accounts_and_strangers_may_not(self, config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_PLATFORM_ENABLED=True)
        assert not local_admin.password_login_allowed(MEMBER_EMAIL)
        assert not local_admin.password_login_allowed(PORTAL_ADMIN_EMAIL)
        assert not local_admin.password_login_allowed("nobody@example.com")


class TestHoldsAdminRole:
    def test_owner_and_admin_but_not_the_rest(self, sqlite_session: Session):
        owner = _account(sqlite_session, OWNER_EMAIL, TenantAccountRole.OWNER)
        admin = _account(sqlite_session, ADMIN_EMAIL, TenantAccountRole.ADMIN)
        member = _account(sqlite_session, MEMBER_EMAIL, TenantAccountRole.EDITOR)
        sqlite_session.commit()
        assert local_admin.holds_admin_role(sqlite_session, owner)
        assert local_admin.holds_admin_role(sqlite_session, admin)
        assert not local_admin.holds_admin_role(sqlite_session, member)
        assert not local_admin.holds_admin_role(sqlite_session, new_id())

    @pytest.mark.parametrize(
        ("linked_provider", "allowed"), [("previous-portal", False), ("github", True), ("google", True)]
    )
    def test_historical_portal_binding_cannot_use_local_admin_fallback(
        self, sqlite_session: Session, linked_provider: str, allowed: bool
    ):
        account_id = _account(sqlite_session, ADMIN_EMAIL, TenantAccountRole.ADMIN, linked_provider=linked_provider)
        assert local_admin.is_local_admin(sqlite_session, account_id) is allowed


TOKEN_PAIR = AccountSessionTokens(access_token="access-token", refresh_token="refresh-token", csrf_token="csrf-token")


@pytest.mark.usefixtures("accounts")
class TestLoginEndpoint:
    @pytest.fixture
    def attempts(
        self, monkeypatch: pytest.MonkeyPatch, config_overrides: Callable[..., None]
    ) -> list[PasswordLoginCommand]:
        """The password sign-ins that reached upstream's service, where the rate limit is."""
        # Cloud skips the setup check, as upstream's own login tests do.
        config_overrides(DEPLOYMENT_EDITION=DeploymentEdition.CLOUD)
        attempts: list[PasswordLoginCommand] = []

        def login_with_password(command: PasswordLoginCommand) -> PasswordLoginResult:
            attempts.append(command)
            return PasswordLoginResult(tokens=TOKEN_PAIR, workspace_found=True)

        services = SimpleNamespace(
            accounts=SimpleNamespace(authentication=SimpleNamespace(login_with_password=login_with_password))
        )
        monkeypatch.setattr(login, "application_services", lambda: services)
        monkeypatch.setattr(login, "extract_remote_ip", lambda _request: "127.0.0.1")
        monkeypatch.setattr(wraps.SystemFeatureService, "is_email_password_login_enabled", lambda: True)
        return attempts

    def _post(self, app: Flask, email: str):
        password = base64.b64encode(b"right-password").decode()
        with app.test_request_context("/login", method="POST", json={"email": email, "password": password}):
            return login.LoginApi().post()

    def test_portal_access_off_leaves_every_email_to_upstream(self, app, attempts, config_overrides):
        config_overrides(STAFFOS_PLATFORM_ENABLED=False)
        assert self._post(app, MEMBER_EMAIL).json["result"] == "success"
        assert [attempt.email for attempt in attempts] == [MEMBER_EMAIL]

    def test_a_local_administrator_goes_on_to_upstream(self, app, attempts, config_overrides):
        config_overrides(STAFFOS_PLATFORM_ENABLED=True)
        assert self._post(app, OWNER_EMAIL).json["result"] == "success"
        assert [attempt.email for attempt in attempts] == [OWNER_EMAIL]

    @pytest.mark.parametrize("email", [MEMBER_EMAIL, PORTAL_ADMIN_EMAIL, "nobody@example.com"])
    def test_everyone_else_is_refused_as_a_wrong_password_is(self, app, attempts, config_overrides, email):
        config_overrides(STAFFOS_PLATFORM_ENABLED=True)
        with pytest.raises(AuthenticationFailedError):
            self._post(app, email)
        assert attempts == []
