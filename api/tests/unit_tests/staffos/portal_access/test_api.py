"""The grant endpoints, called below the sign-in decorators.

``setup_required`` / ``login_required`` are upstream's and tested there; what is ours is
everything from ``with_session`` inwards -- the order the injected arguments arrive in, the
identity the guard left behind, and how rule violations become HTTP answers.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from uuid import UUID

import pytest
from flask import Flask
from sqlalchemy.orm import Session

from controllers.staffos import portal_access_api
from libs.login import AccountWithTenant
from staffos.portal_access.identity import GatewayCredentials
from staffos.portal_access.models import ResourceType
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    FakeDirectory,
    grant,
    make_agent,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()


def _below_sign_in(view: Callable[..., object]) -> Callable[..., object]:
    """The handler as ``with_session`` sees it: upstream's admission decorators peeled off."""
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


def _call(method: str, agent_id: str, body: dict[str, object] | None = None, *, kind: str = "agents"):
    app = Flask(__name__)
    resource = portal_access_api.PortalAccessResourceGrants()
    handler = _below_sign_in(getattr(portal_access_api.PortalAccessResourceGrants, method))
    with app.test_request_context(method=method.upper(), json=body):
        return handler(resource, kind=kind, resource_id=UUID(agent_id))


def _access(kind: str, resource_id: str):
    resource = portal_access_api.PortalAccessResourceAccess()
    handler = _below_sign_in(portal_access_api.PortalAccessResourceAccess.get)
    with Flask(__name__).test_request_context():
        return handler(resource, kind=kind, resource_id=UUID(resource_id))


def test_owner_reads_then_saves(sqlite_session: Session, caller):
    agent_id = make_agent(sqlite_session, created_by=ME)
    sqlite_session.commit()
    caller()

    loaded, status = _call("get", agent_id)
    assert status == 200
    assert loaded["grants"] == []

    grant = {"subject_type": "org", "subject_id": "100", "level": "edit"}
    saved, status = _call("put", agent_id, {"grants": [grant], "version": loaded["version"]})
    assert status == 200
    assert saved["grants"][0]["subject_name"] == "平台部"
    assert saved["grants"][0]["level"] == "edit"
    assert saved["levels"] == ["view", "edit"]
    assert saved["version"] != loaded["version"]


def test_skills_are_addressed_by_their_kind(sqlite_session: Session, caller):
    skill_id = make_skill(sqlite_session, created_by=ME)
    sqlite_session.commit()
    caller()
    loaded, status = _call("get", skill_id, kind="skills")
    assert status == 200
    _, status = _call("get", skill_id, kind="agents")
    assert status == 404
    _, status = _call("get", skill_id, kind="datasets")
    assert status == 404
    assert loaded["grants"] == []


def test_access_reports_the_keys_and_whether_access_is_managed(sqlite_session: Session, caller):
    mine = make_skill(sqlite_session, created_by=ME)
    viewed = make_skill(sqlite_session, created_by=new_id())
    hidden = make_skill(sqlite_session, created_by=new_id())
    grant(sqlite_session, viewed, resource_type=ResourceType.SKILL)
    sqlite_session.commit()
    caller()
    body, status = _access("skills", mine)
    assert status == 200
    assert body["can_manage_access"] is True
    assert "skill.delete" in body["permission_keys"]
    body, status = _access("skills", viewed)
    assert body == {"permission_keys": ["skill.view"], "can_manage_access": False}
    _, status = _access("skills", hidden)
    assert status == 404


def test_a_stale_save_is_412(sqlite_session: Session, caller):
    agent_id = make_agent(sqlite_session, created_by=ME)
    sqlite_session.commit()
    caller()
    body, status = _call("put", agent_id, {"grants": [], "version": "stale"})
    assert status == 412
    assert body["code"] == "grants_changed"


def test_without_the_grant_function_the_page_is_403(sqlite_session: Session, caller):
    agent_id = make_agent(sqlite_session, created_by=ME)
    sqlite_session.commit()
    caller(make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:grant"}))
    _, status = _call("get", agent_id)
    assert status == 403


def test_an_agent_of_another_workspace_is_404(caller):
    caller()
    _, status = _call("get", new_id())
    assert status == 404
