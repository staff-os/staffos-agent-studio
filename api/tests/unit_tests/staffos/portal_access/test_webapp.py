"""Web apps held to the portal: the mode an App is in, who is on its list, the gate on upstream's
``web`` blueprint, and the console endpoints that change it."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
import sqlalchemy as sa
from flask import Blueprint, Flask, Response
from sqlalchemy.orm import Session

from configs.staffos import StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig
from controllers.staffos import portal_access_api
from extensions import ext_staffos
from libs.datetime_utils import naive_utc_now
from libs.login import AccountWithTenant
from libs.passport import PassportService
from models.account import AccountIntegrate, TenantAccountRole
from models.model import Site
from staffos.portal_access import webapp
from staffos.portal_access.gateway import GatewayRejectedError, GatewayUnavailableError
from staffos.portal_access.identity import GatewayCredentials
from staffos.portal_access.models import (
    WEBAPP_RESOURCE_TYPE,
    ResourceGrant,
    ResourceGrantAudit,
    ResourceType,
    SubjectType,
    WebAppAccessMode,
    WebAppAccessSetting,
)
from tests.unit_tests.staffos.portal_access.support import (
    BASE_TIME,
    TENANT,
    FakeDirectory,
    grant,
    insert,
    join,
    make_agent,
    make_app,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()
OWNER = new_id()


def _site(session: Session, app_id: str, code: str) -> None:
    insert(
        session,
        Site,
        id=new_id(),
        app_id=app_id,
        title="site",
        default_language="zh-Hans",
        customize_token_strategy="not_allow",
        code=code,
        status="normal",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


def _mode(session: Session, app_id: str, mode: WebAppAccessMode | str) -> None:
    insert(
        session,
        WebAppAccessSetting,
        id=new_id(),
        tenant_id=TENANT,
        app_id=app_id,
        access_mode=str(mode),
        updated_by=OWNER,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


def _listed(session: Session, app_id: str, **values: object) -> None:
    insert(
        session,
        ResourceGrant,
        id=new_id(),
        tenant_id=TENANT,
        resource_type=WEBAPP_RESOURCE_TYPE,
        resource_id=app_id,
        subject_type=values.pop("subject_type", SubjectType.USER),
        subject_id=values.pop("subject_id", "1001"),
        subject_name="",
        include_descendants=values.pop("include_descendants", False),
        level="use",
        expires_at=values.pop("expires_at", None),
        created_by=OWNER,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


def _link(session: Session, account_id: str, open_id: str = "1001") -> None:
    insert(
        session,
        AccountIntegrate,
        id=new_id(),
        account_id=account_id,
        provider="staffos",
        open_id=open_id,
        encrypted_token="",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


class TestEffectiveMode:
    def test_an_app_nobody_set_is_for_portal_users(self):
        assert webapp.effective_mode(None) is WebAppAccessMode.ORGANIZATION

    def test_public_reads_as_organization_where_public_is_not_allowed(self, config_overrides: Callable[..., None]):
        assert webapp.effective_mode("public") is WebAppAccessMode.PUBLIC
        config_overrides(WEBAPP_PUBLIC_ACCESS_ENABLED=False)
        assert webapp.effective_mode("public") is WebAppAccessMode.ORGANIZATION

    def test_an_unknown_value_is_closed(self):
        assert webapp.effective_mode("everyone") is WebAppAccessMode.SPECIFIC


class TestMayUse:
    def test_someone_on_the_list(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        _listed(sqlite_session, app_id)
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, app_id, make_identity()) is True
        assert webapp.may_use(sqlite_session, TENANT, app_id, make_identity("2002")) is False

    def test_an_organization_above_reaches_only_with_descendants(self, sqlite_session: Session):
        reaching = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        stopping = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        _listed(sqlite_session, reaching, subject_type=SubjectType.ORG, subject_id="10", include_descendants=True)
        _listed(sqlite_session, stopping, subject_type=SubjectType.ORG, subject_id="10")
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, reaching, make_identity()) is True
        assert webapp.may_use(sqlite_session, TENANT, stopping, make_identity()) is False

    def test_an_expired_entry_does_not_count(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        _listed(sqlite_session, app_id, expires_at=naive_utc_now() - timedelta(minutes=1))
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, app_id, make_identity()) is False

    def test_a_console_grant_on_the_app_or_its_agent_counts(self, sqlite_session: Session):
        plain = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        grant(sqlite_session, plain, resource_type=ResourceType.APP)
        agent_app = make_app(sqlite_session, created_by=OWNER)
        agent_id = make_agent(sqlite_session, created_by=OWNER, app_id=agent_app)
        grant(sqlite_session, agent_id)
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, plain, make_identity()) is True
        assert webapp.may_use(sqlite_session, TENANT, agent_app, make_identity()) is True

    def test_owners_and_administrators_count_once_linked(self, sqlite_session: Session):
        mine = make_app(sqlite_session, created_by=ME, mode="workflow")
        theirs = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        sqlite_session.commit()
        # Not linked to an account yet: nobody to be an owner.
        assert webapp.may_use(sqlite_session, TENANT, mine, make_identity()) is False
        _link(sqlite_session, ME)
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, mine, make_identity()) is True
        assert webapp.may_use(sqlite_session, TENANT, theirs, make_identity()) is False
        join(sqlite_session, ME, TenantAccountRole.ADMIN)
        sqlite_session.commit()
        assert webapp.may_use(sqlite_session, TENANT, theirs, make_identity()) is True


# -- the gate -------------------------------------------------------------------------------


@pytest.fixture
def web_app() -> Flask:
    app = Flask(__name__)
    bp = Blueprint("web", __name__, url_prefix="/api")

    for rule in ("/passport", "/site", "/login/status", "/system-features"):
        bp.add_url_rule(rule, rule, lambda: "ok", methods=["GET", "OPTIONS"])
    app.register_blueprint(bp)

    other = Blueprint("console", __name__, url_prefix="/console/api")
    other.add_url_rule("/site", "site", lambda: "ok")
    app.register_blueprint(other)
    return app


@pytest.fixture
def portal(monkeypatch: pytest.MonkeyPatch) -> Callable[[object], None]:
    """What the gateway answers for the browser's session: an identity, or an exception."""

    def answer(value: object) -> None:
        def resolve(*_: object):
            if isinstance(value, Exception):
                raise value
            return value, False

        monkeypatch.setattr(webapp.identities, "resolve", resolve)

    return answer


SIGNED_IN = {"Cookie": "STAFFOS_SID=abc", "User-Agent": "UA/1"}


def _gate(app: Flask, path: str, headers: dict[str, str] | None = None, method: str = "GET") -> Response | None:
    with app.test_request_context(path, method=method, headers=headers or {}):
        return webapp.before_request()


def _body(response: Response | None) -> dict[str, object]:
    assert response is not None
    return json.loads(response.get_data(as_text=True))


class TestGate:
    @pytest.fixture
    def app_id(self, sqlite_session: Session) -> str:
        app_id = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        _site(sqlite_session, app_id, "abc")
        sqlite_session.commit()
        return app_id

    def test_a_public_app_is_left_alone(self, web_app: Flask, sqlite_session: Session, app_id: str):
        _mode(sqlite_session, app_id, WebAppAccessMode.PUBLIC)
        sqlite_session.commit()
        assert _gate(web_app, "/api/passport", {"X-App-Code": "abc"}) is None

    @pytest.mark.usefixtures("app_id")
    def test_an_app_nobody_set_needs_the_portal(self, web_app: Flask, portal: Callable[[object], None]):
        refused = _gate(web_app, "/api/passport", {"X-App-Code": "abc"})
        assert refused is not None
        assert refused.status_code == 401
        assert _body(refused)["code"] == "web_sso_auth_required"

        portal(make_identity())
        assert _gate(web_app, "/api/passport", {"X-App-Code": "abc", **SIGNED_IN}) is None

    @pytest.mark.parametrize(
        ("answer", "status", "code"),
        [
            (GatewayRejectedError("expired"), 401, "web_sso_auth_required"),
            (GatewayUnavailableError("down"), 503, "portal_access_unavailable"),
        ],
    )
    @pytest.mark.usefixtures("app_id")
    def test_a_session_the_gateway_does_not_vouch_for(
        self,
        web_app: Flask,
        portal: Callable[[object], None],
        answer: Exception,
        status: int,
        code: str,
    ):
        portal(answer)
        refused = _gate(web_app, "/api/site", {"X-App-Code": "abc", **SIGNED_IN})
        assert refused is not None
        assert refused.status_code == status
        assert _body(refused)["code"] == code

    def test_specific_turns_away_who_is_not_on_the_list(
        self, web_app: Flask, sqlite_session: Session, app_id: str, portal: Callable[[object], None]
    ):
        _mode(sqlite_session, app_id, WebAppAccessMode.SPECIFIC)
        _listed(sqlite_session, app_id, subject_id="2002")
        sqlite_session.commit()

        portal(make_identity())
        refused = _gate(web_app, "/api/site", {"X-App-Code": "abc", "Accept-Language": "zh-CN", **SIGNED_IN})
        assert refused is not None
        assert refused.status_code == 401
        body = _body(refused)
        assert body["code"] == "web_app_access_denied"
        assert "没有使用此应用的权限" in str(body["message"])

        portal(make_identity("2002"))
        assert _gate(web_app, "/api/site", {"X-App-Code": "abc", **SIGNED_IN}) is None

    def test_the_passport_names_its_app_too(
        self, web_app: Flask, sqlite_session: Session, app_id: str, config_overrides: Callable[..., None]
    ):
        # A passport for the closed App, sent with the code of an open one: upstream's routes
        # believe the passport, so the header alone must not decide.
        config_overrides(SECRET_KEY="staffos-webapp-gate-test-secret-key-0123456789")
        open_app = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        _site(sqlite_session, open_app, "open")
        _mode(sqlite_session, open_app, WebAppAccessMode.PUBLIC)
        sqlite_session.commit()
        passport = PassportService().issue({"app_id": app_id, "app_code": "abc", "end_user_id": new_id()})

        refused = _gate(web_app, "/api/site", {"X-App-Code": "open", "X-App-Passport": passport})
        assert refused is not None
        assert _body(refused)["code"] == "web_sso_auth_required"
        assert _gate(web_app, "/api/site", {"X-App-Code": "open"}) is None

    @pytest.mark.parametrize("switch", [True, False])
    def test_the_person_let_in_is_noted_for_the_invocation_log(
        self,
        web_app: Flask,
        app_id: str,
        portal: Callable[[object], None],
        monkeypatch: pytest.MonkeyPatch,
        config_overrides: Callable[..., None],
        switch: bool,
    ):
        config_overrides(
            SECRET_KEY="staffos-webapp-gate-test-secret-key-0123456789", STAFFOS_INVOCATION_LOG_ENABLED=switch
        )
        noted: list[tuple[set[str], str, str]] = []
        monkeypatch.setattr(
            webapp.portal_users,
            "remember",
            lambda ids, *, external_user_id, display_name: noted.append((set(ids), external_user_id, display_name)),
        )
        end_user_id = new_id()
        passport = PassportService().issue({"app_id": app_id, "app_code": "abc", "end_user_id": end_user_id})

        portal(make_identity())
        assert _gate(web_app, "/api/site", {"X-App-Code": "abc", "X-App-Passport": passport, **SIGNED_IN}) is None
        assert noted == ([({end_user_id}, "1001", "张三")] if switch else [])

    @pytest.mark.usefixtures("app_id")
    def test_login_status_answers_signed_out_instead_of_refusing(self, web_app: Flask):
        answered = _gate(web_app, "/api/login/status?app_code=abc")
        assert answered is not None
        assert answered.status_code == 200
        assert _body(answered) == {"logged_in": False, "app_logged_in": False}

    @pytest.mark.parametrize(
        ("path", "method"),
        [
            ("/api/system-features", "GET"),
            ("/api/passport", "OPTIONS"),
            ("/console/api/site", "GET"),
            ("/api/no-such-route", "GET"),
        ],
    )
    @pytest.mark.usefixtures("app_id")
    def test_routes_that_are_not_its_business(self, web_app: Flask, path: str, method: str):
        assert _gate(web_app, path, {"X-App-Code": "abc"}, method) is None

    @pytest.mark.usefixtures("app_id")
    def test_a_request_naming_no_app_is_left_to_the_route(self, web_app: Flask):
        assert _gate(web_app, "/api/site") is None
        assert _gate(web_app, "/api/site", {"X-App-Code": "nope"}) is None


# -- the console ----------------------------------------------------------------------------


def _below_sign_in(view: Callable[..., object]) -> Callable[..., object]:
    func: object = view
    while func is not None:
        if func.__code__.co_qualname.startswith("with_session"):  # type: ignore[attr-defined]
            return func  # type: ignore[return-value]
        func = getattr(func, "__wrapped__", None)
    raise AssertionError("with_session is no longer on the handler")


@pytest.fixture
def caller(monkeypatch: pytest.MonkeyPatch):
    def sign_in(identity=None) -> None:
        signed_in = AccountWithTenant(account=SimpleNamespace(id=ME), tenant_id=TENANT)  # type: ignore[arg-type]
        monkeypatch.setattr("controllers.console.wraps.current_account_with_tenant", lambda: signed_in)
        monkeypatch.setattr(portal_access_api, "current_account_with_tenant", lambda: signed_in)
        monkeypatch.setattr(portal_access_api.identities, "current", lambda: identity or make_identity())
        monkeypatch.setattr(
            portal_access_api.identities, "credentials_from", lambda _request: GatewayCredentials("s", "UA")
        )
        monkeypatch.setattr(portal_access_api.guards, "client", FakeDirectory())

    return sign_in


def _call(method: str, resource_id: str, body: dict[str, object] | None = None, *, kind: str = "apps"):
    resource = portal_access_api.PortalAccessWebAppAccess()
    handler = _below_sign_in(getattr(portal_access_api.PortalAccessWebAppAccess, method))
    with Flask(__name__).test_request_context(method=method.upper(), json=body):
        return handler(resource, kind=kind, resource_id=UUID(resource_id))


def _console_grants(app_id: str):
    """The App's console grants, as the grants page reads them."""
    resource = portal_access_api.PortalAccessResourceGrants()
    handler = _below_sign_in(portal_access_api.PortalAccessResourceGrants.get)
    with Flask(__name__).test_request_context():
        return handler(resource, kind="apps", resource_id=UUID(app_id))


class TestConsole:
    def test_an_owner_reads_the_default_then_names_people(self, sqlite_session: Session, caller):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        caller()

        loaded, status = _call("get", app_id)
        assert status == 200
        assert loaded["access_mode"] == "organization"
        assert loaded["subjects"] == []
        assert loaded["modes"] == ["public", "organization", "specific"]

        body = {
            "access_mode": "specific",
            "subjects": [{"subject_type": "org", "subject_id": "100"}],
            "version": loaded["version"],
        }
        saved, status = _call("put", app_id, body)
        assert status == 200
        assert saved["access_mode"] == "specific"
        assert saved["subjects"][0]["subject_name"] == "平台部"
        assert saved["subjects"][0]["level"] == "use"
        assert saved["version"] != loaded["version"]

        stored = sqlite_session.scalar(
            sa.select(WebAppAccessSetting.access_mode).where(WebAppAccessSetting.app_id == app_id)
        )
        assert stored == "specific"
        audit = sqlite_session.scalar(sa.select(ResourceGrantAudit).where(ResourceGrantAudit.resource_id == app_id))
        assert audit is not None
        assert audit.resource_type == WEBAPP_RESOURCE_TYPE
        assert audit.event == "webapp_access.replaced"
        assert json.loads(audit.detail)["before"]["access_mode"] == "organization"

    def test_the_list_never_shows_on_the_console_grants(self, sqlite_session: Session, caller):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        _listed(sqlite_session, app_id)
        sqlite_session.commit()
        caller()
        body, status = _console_grants(app_id)
        assert status == 200
        assert body["grants"] == []

    def test_an_agent_is_managed_through_its_app(self, sqlite_session: Session, caller):
        agent_app = make_app(sqlite_session, created_by=ME)
        agent_id = make_agent(sqlite_session, created_by=ME, app_id=agent_app)
        sqlite_session.commit()
        caller()
        loaded, status = _call("get", agent_id, kind="agents")
        assert status == 200
        body = {"access_mode": "public", "subjects": [], "version": loaded["version"]}
        _, status = _call("put", agent_id, body, kind="agents")
        assert status == 200
        stored = sqlite_session.scalar(
            sa.select(WebAppAccessSetting.access_mode).where(WebAppAccessSetting.app_id == agent_app)
        )
        assert stored == "public"
        # The Agent App itself is no resource of its own here.
        _, status = _call("get", agent_app)
        assert status == 404

    def test_public_is_refused_where_it_is_not_allowed(
        self, sqlite_session: Session, caller, config_overrides: Callable[..., None]
    ):
        config_overrides(WEBAPP_PUBLIC_ACCESS_ENABLED=False)
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        caller()
        loaded, _ = _call("get", app_id)
        assert loaded["modes"] == ["organization", "specific"]
        body, status = _call("put", app_id, {"access_mode": "public", "subjects": [], "version": loaded["version"]})
        assert status == 400
        assert body["code"] == "public_access_disabled"

    def test_a_stale_save_is_412(self, sqlite_session: Session, caller):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        caller()
        body, status = _call("put", app_id, {"access_mode": "organization", "subjects": [], "version": "stale"})
        assert status == 412
        assert body["code"] == "grants_changed"

    def test_somebody_out_of_sight_is_refused(self, sqlite_session: Session, caller):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        caller()
        loaded, _ = _call("get", app_id)
        body = {
            "access_mode": "specific",
            "subjects": [{"subject_type": "user", "subject_id": "3003"}],
            "version": loaded["version"],
        }
        reply, status = _call("put", app_id, body)
        assert status == 403
        assert reply["code"] == "subject_out_of_scope"

    def test_only_managers_and_only_apps_and_agents(self, sqlite_session: Session, caller):
        theirs = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        grant(sqlite_session, theirs, resource_type=ResourceType.APP)
        skill_id = make_skill(sqlite_session, created_by=ME)
        sqlite_session.commit()
        caller()
        _, status = _call("get", theirs)
        assert status == 403
        _, status = _call("get", skill_id, kind="skills")
        assert status == 404


# -- switch and wiring ----------------------------------------------------------------------


class TestSwitch:
    class _Config(StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig):
        pass

    @pytest.mark.parametrize(("mode", "expected"), [(True, True), (False, False)])
    def test_unset_follows_the_enterprise_mode(self, monkeypatch: pytest.MonkeyPatch, mode: bool, expected: bool):
        monkeypatch.delenv("STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED", raising=False)
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", str(mode).lower())
        assert self._Config().STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED is expected

    def test_an_explicit_value_wins_over_the_mode(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", "true")
        monkeypatch.setenv("STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED", "false")
        assert self._Config().STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED is False

    @pytest.mark.parametrize(("portal_access", "switch", "expected"), [(True, True, True), (False, True, False)])
    def test_enforced_needs_portal_access(
        self, config_overrides: Callable[..., None], portal_access: bool, switch: bool, expected: bool
    ):
        config_overrides(STAFFOS_PLATFORM_ENABLED=portal_access, STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED=switch)
        assert webapp.enforced() is expected


@pytest.mark.parametrize(("switch", "registered"), [(True, 1), (False, 0)])
def test_the_gate_is_registered_with_the_switch(config_overrides: Callable[..., None], switch: bool, registered: int):
    config_overrides(STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED=switch)
    hooks: list[object] = []
    ext_staffos._register_webapp_access_control(SimpleNamespace(before_request=hooks.append))  # type: ignore[arg-type]
    assert hooks == [webapp.before_request] * registered


def test_the_open_routes_are_upstream_routes():
    """Every rule the gate leaves open, and the one it answers itself, is a route upstream still
    serves: a renamed route would otherwise fall out of the list without a sound -- closed, but
    with the page that calls it stuck."""
    from controllers.web import bp as web_bp

    app = Flask(__name__)
    app.register_blueprint(web_bp)
    rules = {rule.rule for rule in app.url_map.iter_rules() if rule.endpoint.startswith("web.")}
    assert webapp.OPEN_RULES | {webapp.LOGIN_STATUS_RULE} <= rules
    assert "/api/passport" in rules
