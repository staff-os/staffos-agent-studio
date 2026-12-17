"""The per-request guard: identity binding, app and agent scenes read off upstream's own
annotations, and skills judged by the id in the path."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from flask import Blueprint, Flask
from sqlalchemy.orm import Session

from controllers.common.rbac import RBACCheck
from controllers.common.rbac.locators import AgentId, PlainApp, Workspace
from core.rbac import RBACPermission
from staffos.portal_access import guard
from staffos.portal_access.gateway import GatewayRejectedError, GatewayUnavailableError
from staffos.portal_access.models import GrantLevel, ResourceType
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    grant,
    make_agent,
    make_app,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()
OWNER = new_id()


class TestAnnotations:
    def test_single_decorator_is_one_group(self):
        from controllers.console.agent.roster import AgentAppApi

        groups = guard.rbac_check_groups(AgentAppApi.put)
        assert [[check.scene for check in group] for group in groups] == [[RBACPermission.AGENT_EDIT]]

    def test_stacked_decorators_are_separate_groups(self):
        from controllers.console.agent.roster import AgentAppCopyApi

        groups = guard.rbac_check_groups(AgentAppCopyApi.post)
        assert {tuple(check.scene for check in group) for group in groups} == {
            (RBACPermission.AGENT_CREATE,),
            (RBACPermission.AGENT_PREVIEW,),
        }

    def test_alternatives_in_one_decorator_stay_together(self):
        from controllers.console.app.app import AppApi

        groups = guard.rbac_check_groups(AppApi.put)
        assert [[check.scene for check in group] for group in groups] == [
            [RBACPermission.APP_EDIT, RBACPermission.AGENT_EDIT]
        ]


@pytest.fixture
def plain_app_locator(monkeypatch: pytest.MonkeyPatch):
    """``PlainApp`` asks upstream's Flask-SQLAlchemy session whether the App is an Agent App."""
    monkeypatch.setattr("controllers.common.rbac.locators.agent_binding", lambda *_: None)


class TestGroupVerdict:
    def test_a_grant_decides_an_agent_scene(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id)
        sqlite_session.commit()
        group = (RBACCheck(RBACPermission.AGENT_EDIT, AgentId()),)
        preview = (RBACCheck(RBACPermission.AGENT_PREVIEW, AgentId()),)
        args = {"agent_id": agent_id}
        assert guard._group_verdict(group, TENANT, ME, make_identity(), args) is False
        assert guard._group_verdict(preview, TENANT, ME, make_identity(), args) is True

    def test_a_missing_agent_is_left_to_the_route(self):
        group = (RBACCheck(RBACPermission.AGENT_EDIT, AgentId()),)
        assert guard._group_verdict(group, TENANT, ME, make_identity(), {"agent_id": new_id()}) is None

    def test_creation_follows_the_function_code(self):
        group = (RBACCheck(RBACPermission.AGENT_CREATE, Workspace()),)
        assert guard._group_verdict(group, TENANT, ME, make_identity(), {}) is True
        no_create = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:create"})
        assert guard._group_verdict(group, TENANT, ME, no_create, {}) is False

    def test_workspace_wide_app_scenes_are_not_judged(self):
        group = (RBACCheck(RBACPermission.APP_CREATE_AND_MANAGEMENT, Workspace()),)
        assert guard._group_verdict(group, TENANT, ME, make_identity(), {}) is None

    @pytest.mark.usefixtures("plain_app_locator")
    def test_a_grant_decides_an_app_scene(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        grant(sqlite_session, app_id, resource_type=ResourceType.APP)
        sqlite_session.commit()
        args = {"app_id": app_id}
        run = (RBACCheck(RBACPermission.APP_TEST_AND_RUN, PlainApp()),)
        edit = (RBACCheck(RBACPermission.APP_EDIT, PlainApp()),)
        delete = (RBACCheck(RBACPermission.APP_DELETE, PlainApp()),)
        assert guard._group_verdict(run, TENANT, ME, make_identity(), args) is True
        assert guard._group_verdict(edit, TENANT, ME, make_identity(), args) is False
        assert guard._group_verdict(delete, TENANT, ME, make_identity(), args) is False

    @pytest.mark.usefixtures("plain_app_locator")
    def test_an_app_owner_holds_every_app_scene(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        delete = (RBACCheck(RBACPermission.APP_DELETE, PlainApp()),)
        assert guard._group_verdict(delete, TENANT, ME, make_identity(), {"app_id": app_id}) is True

    def test_an_unannotated_app_route_needs_the_app_to_be_visible(self, sqlite_session: Session):
        hidden = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        shown = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        grant(sqlite_session, shown, resource_type=ResourceType.APP)
        sqlite_session.commit()
        assert guard._app_hidden(TENANT, ME, make_identity(), {"app_id": hidden}) is True
        assert guard._app_hidden(TENANT, ME, make_identity(), {"app_id": shown}) is False
        assert guard._app_hidden(TENANT, ME, make_identity(), {"app_id": new_id()}) is False


class TestSkills:
    def _run(self, app: Flask, method: str, path: str):
        with app.test_request_context(path, method=method):
            from flask import request

            request.url_rule, request.view_args = app.url_map.bind("").match(path, method=method, return_rule=True)
            return guard.enforce_skill(TENANT, ME, make_identity())

    @pytest.fixture
    def skill_app(self) -> Flask:
        app = Flask(__name__)
        bp = Blueprint("console", __name__)

        @bp.route("/skills/<string:skill_id>", methods=["GET", "PATCH", "DELETE"])
        def skill(skill_id: str) -> str:
            return skill_id

        app.register_blueprint(bp)
        return app

    def test_viewers_read_but_do_not_change(self, sqlite_session: Session, skill_app):
        skill_id = make_skill(sqlite_session, created_by=OWNER)
        grant(sqlite_session, skill_id, resource_type=ResourceType.SKILL)
        sqlite_session.commit()
        assert self._run(skill_app, "GET", f"/skills/{skill_id}") is None
        assert self._run(skill_app, "PATCH", f"/skills/{skill_id}").status_code == 403

    def test_editors_change_but_only_owners_delete(self, sqlite_session: Session, skill_app, monkeypatch):
        from controllers.console.workspace.skills import WorkspaceSkillApi

        skill_id = make_skill(sqlite_session, created_by=OWNER)
        grant(sqlite_session, skill_id, resource_type=ResourceType.SKILL, level=GrantLevel.EDIT)
        mine = make_skill(sqlite_session, created_by=ME)
        sqlite_session.commit()
        assert self._run(skill_app, "PATCH", f"/skills/{skill_id}") is None
        # Deleting the skill itself carries upstream's delete scene; that is what names the key.
        monkeypatch.setattr(guard, "_view_method", lambda: WorkspaceSkillApi.delete)
        assert self._run(skill_app, "DELETE", f"/skills/{skill_id}").status_code == 403
        assert self._run(skill_app, "DELETE", f"/skills/{mine}") is None

    def test_strangers_are_refused_and_missing_skills_left_to_the_route(self, sqlite_session: Session, skill_app):
        skill_id = make_skill(sqlite_session, created_by=OWNER)
        sqlite_session.commit()
        assert self._run(skill_app, "GET", f"/skills/{skill_id}").status_code == 403
        assert self._run(skill_app, "GET", f"/skills/{new_id()}") is None

    def test_the_route_scene_names_the_key(self):
        from controllers.console.workspace.skills import WorkspaceSkillApi, WorkspaceSkillPublishApi

        with Flask(__name__).test_request_context("/", method="POST"):
            assert guard.skill_key_for_request(WorkspaceSkillPublishApi.post) == "skill.publish"
            assert guard.skill_key_for_request(WorkspaceSkillApi.delete) == "skill.delete"
            assert guard.skill_key_for_request(None) == "skill.edit"


@pytest.fixture
def console_app() -> Flask:
    app = Flask(__name__)
    bp = Blueprint("console", __name__)

    @bp.route("/console/api/ping")
    def ping() -> str:
        return "ok"

    app.register_blueprint(bp)
    return app


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch):
    def sign_in(account_id: str | None = ME, open_id: str | None = "1001", admin: bool = False) -> None:
        account = None if account_id is None else SimpleNamespace(id=account_id, role="editor")
        monkeypatch.setattr(guard, "current_account_with_tenant_optional", lambda: (account, TENANT))
        monkeypatch.setattr(guard, "linked_open_id", lambda *_: open_id)
        # A workspace owner or admin when `admin`: without a link, that is a local administrator.
        monkeypatch.setattr(guard.local_admin, "holds_admin_role", lambda *_: admin)
        monkeypatch.setattr(guard, "sync_account_role", lambda aid, _identity: synced.append(aid))

    synced: list[str] = []
    sign_in.synced = synced  # type: ignore[attr-defined]
    return sign_in


def _resolve_with(monkeypatch: pytest.MonkeyPatch, answer: object, fresh: bool = False) -> None:
    def resolve(*_: object):
        if isinstance(answer, Exception):
            raise answer
        return answer, fresh

    monkeypatch.setattr(guard.identities, "resolve", resolve)


HEADERS = {"Cookie": "STAFFOS_SID=abc", "User-Agent": "UA/1"}


class TestBeforeRequest:
    def _run(self, app: Flask, headers: dict[str, str] = HEADERS):
        with app.test_request_context("/console/api/ping", headers=headers):
            return guard.before_request()

    def test_requests_without_an_account_are_not_ours(self, console_app, signed_in):
        signed_in(account_id=None)
        assert self._run(console_app, headers={}) is None

    def test_no_gateway_session_ends_the_console_session(self, console_app, signed_in):
        signed_in()
        response = self._run(console_app, headers={"User-Agent": "UA/1"})
        assert response is not None
        assert response.status_code == 401
        assert response.headers.getlist("Set-Cookie")

    def test_a_refused_session_ends_the_console_session(self, console_app, signed_in, monkeypatch):
        signed_in()
        _resolve_with(monkeypatch, GatewayRejectedError("gone"))
        assert self._run(console_app).status_code == 401

    def test_an_unreachable_gateway_is_503_not_a_pass(self, console_app, signed_in, monkeypatch):
        signed_in()
        _resolve_with(monkeypatch, GatewayUnavailableError("down"))
        response = self._run(console_app)
        assert response.status_code == 503
        assert json.loads(response.get_data())["code"] == "portal_access_unavailable"

    def test_another_persons_portal_session_ends_the_console_session(self, console_app, signed_in, monkeypatch):
        signed_in(open_id="2002")
        _resolve_with(monkeypatch, make_identity("1001"))
        assert self._run(console_app).status_code == 401

    def test_an_unlinked_account_cannot_stay_signed_in(self, console_app, signed_in, monkeypatch):
        signed_in(open_id=None)
        _resolve_with(monkeypatch, make_identity("1001"))
        assert self._run(console_app).status_code == 401

    def test_a_matching_session_passes_and_is_remembered(self, console_app, signed_in, monkeypatch):
        signed_in()
        _resolve_with(monkeypatch, make_identity("1001"))
        monkeypatch.setattr(guard, "enforce_scenes", lambda *_: None)
        with console_app.test_request_context("/console/api/ping", headers=HEADERS):
            assert guard.before_request() is None
            assert guard.identities.current().external_user_id == "1001"
        assert signed_in.synced == []

    @pytest.mark.usefixtures("fake_redis")
    def test_a_dead_session_in_front_of_the_live_one_is_passed_over(self, console_app, signed_in, monkeypatch):
        # The browser sends a stale SESSION from another cookie scope first; signing in to the
        # portal again does not replace it, so it must not be what decides.
        signed_in()
        monkeypatch.setattr(guard, "enforce_scenes", lambda *_: None)

        def verify(session_id: str, _user_agent: str):
            if session_id != "live":
                raise GatewayRejectedError("no gateway session")
            return make_identity("1001")

        monkeypatch.setattr(guard.client, "verify", verify)
        headers = {"Cookie": "STAFFOS_SID=dead; STAFFOS_SID=live", "User-Agent": "UA/1"}
        with console_app.test_request_context("/console/api/ping", headers=headers) as ctx:
            assert guard.before_request() is None
            assert guard.identities.current().external_user_id == "1001"
            assert guard.identities.credentials_from(ctx.request).session_id == "live"

    def test_roles_are_synced_on_fresh_verification_only(self, console_app, signed_in, monkeypatch):
        signed_in()
        _resolve_with(monkeypatch, make_identity("1001"), fresh=True)
        monkeypatch.setattr(guard, "enforce_scenes", lambda *_: None)
        assert self._run(console_app) is None
        assert signed_in.synced == [ME]

    def test_other_blueprints_are_untouched(self, signed_in):
        app = Flask(__name__)

        @app.route("/v1/ping")
        def ping() -> str:
            return "ok"

        signed_in()
        with app.test_request_context("/v1/ping"):
            assert guard.before_request() is None


class TestLocalAdministrators:
    """Workspace owners and admins that no gateway user is linked to."""

    @pytest.fixture(autouse=True)
    def gateway(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """What the gateway was asked. Nothing may be asked on a local administrator's behalf."""
        asked: list[str] = []

        def resolve(*_: object):
            asked.append("resolve")
            return make_identity("1001"), False

        monkeypatch.setattr(guard.identities, "resolve", resolve)
        monkeypatch.setattr(guard.client, "logout", lambda *_: asked.append("logout"))
        monkeypatch.setattr(guard, "enforce_scenes", lambda *_: None)
        return asked

    def _run(self, app: Flask, headers: dict[str, str] = HEADERS):
        with app.test_request_context("/console/api/ping", headers=headers):
            response = guard.before_request()
            remembered = guard.identities.current()
        return response, remembered

    def test_an_unlinked_admin_passes_without_a_portal_session(self, console_app, signed_in, gateway):
        signed_in(open_id=None, admin=True)
        response, remembered = self._run(console_app, headers={"User-Agent": "UA/1"})
        assert response is None
        # No identity: the filters leave the lists to upstream's role checks.
        assert remembered is None
        assert gateway == []
        assert signed_in.synced == []

    def test_a_portal_session_on_the_request_is_not_looked_at(self, console_app, signed_in, gateway):
        signed_in(open_id=None, admin=True)
        response, remembered = self._run(console_app)
        assert response is None
        assert remembered is None
        assert gateway == []

    def test_signing_out_leaves_the_portal_alone(self, console_app, signed_in, gateway, monkeypatch):
        signed_in(open_id=None, admin=True)
        monkeypatch.setattr(guard, "_view_class_name", lambda: guard._LOGOUT_VIEW)
        response, _ = self._run(console_app)
        assert response is None
        assert gateway == []

    def test_others_still_sign_the_portal_out(self, console_app, signed_in, gateway, monkeypatch):
        signed_in()
        monkeypatch.setattr(guard, "_view_class_name", lambda: guard._LOGOUT_VIEW)
        self._run(console_app)
        assert gateway == ["logout"]

    def test_a_linked_admin_is_still_bound_to_its_gateway_user(self, console_app, signed_in, gateway):
        signed_in(open_id="2002", admin=True)
        response, _ = self._run(console_app, headers={"User-Agent": "UA/1"})
        assert response.status_code == 401
        response, _ = self._run(console_app)
        assert response.status_code == 401
        assert gateway == ["resolve"]

    def test_a_linked_admin_with_its_own_session_passes_as_before(self, console_app, signed_in):
        signed_in(open_id="1001", admin=True)
        response, remembered = self._run(console_app)
        assert response is None
        assert remembered.external_user_id == "1001"

    def test_an_unlinked_member_is_still_signed_out(self, console_app, signed_in):
        signed_in(open_id=None)
        response, _ = self._run(console_app, headers={"User-Agent": "UA/1"})
        assert response.status_code == 401
