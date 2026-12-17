"""Saving a resource's grants: who may, what is stored, and what is refused."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from staffos.portal_access import grants
from staffos.portal_access.identity import GatewayCredentials
from staffos.portal_access.models import GrantLevel, ResourceGrant, ResourceGrantAudit, ResourceType
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    FakeDirectory,
    grant,
    make_agent,
    make_app,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()
OWNER = new_id()
CREDS = GatewayCredentials("sess", "UA")


def _agent(session: Session, created_by: str = ME) -> grants.Resource:
    agent_id = make_agent(session, created_by=created_by)
    session.commit()
    resource = grants.load_resource(session, TENANT, ResourceType.AGENT, agent_id)
    assert resource is not None
    return resource


def _replace(session: Session, resource, payload, *, identity=None, version=None, account_id: str = ME):
    if version is None:
        version = grants.version(grants.current(session, resource))
    return grants.replace(
        session,
        resource,
        account_id=account_id,
        identity=identity or make_identity(),
        credentials=CREDS,
        client=FakeDirectory(),  # type: ignore[arg-type]
        payload=payload,
        expected_version=version,
    )


def _org(subject_id: str = "100", level: str = "edit", **extra):
    return {"subject_type": "org", "subject_id": subject_id, "level": level, **extra}


class TestParse:
    def test_descendants_only_apply_to_organizations(self):
        (parsed,) = grants.parse(
            [{"subject_type": "user", "subject_id": "2002", "level": "view", "include_descendants": True}]
        )
        assert parsed.include_descendants is False

    @pytest.mark.parametrize(
        "payload",
        [
            "nope",
            [{"subject_type": "team", "subject_id": "1", "level": "view"}],
            [{"subject_type": "org", "subject_id": "1.5", "level": "view"}],
            [_org(level="owner")],
            [{"subject_type": "org", "subject_id": "100"}],
            [_org(), _org()],
            [_org(expires_at="tomorrow")],
        ],
    )
    def test_malformed_lists_are_refused(self, payload):
        with pytest.raises(grants.GrantError):
            grants.parse(payload)


class TestLoad:
    def test_agent_apps_and_workflow_local_agents_carry_no_grants_of_their_own(self, sqlite_session: Session):
        from models.agent import AgentScope

        agent_app = make_app(sqlite_session, created_by=ME)
        make_agent(sqlite_session, created_by=ME, app_id=agent_app)
        local = make_agent(sqlite_session, created_by=ME, scope=AgentScope.WORKFLOW_ONLY)
        plain = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        assert grants.load_resource(sqlite_session, TENANT, ResourceType.APP, agent_app) is None
        assert grants.load_resource(sqlite_session, TENANT, ResourceType.AGENT, local) is None
        assert grants.load_resource(sqlite_session, TENANT, ResourceType.APP, plain) is not None

    def test_a_resource_of_another_type_is_not_found(self, sqlite_session: Session):
        skill_id = make_skill(sqlite_session, created_by=ME)
        sqlite_session.commit()
        assert grants.load_resource(sqlite_session, TENANT, ResourceType.AGENT, skill_id) is None
        assert grants.load_resource(sqlite_session, TENANT, ResourceType.SKILL, skill_id) is not None


class TestReplace:
    def test_owner_saves_and_an_audit_row_is_written(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        saved = _replace(sqlite_session, resource, [_org(include_descendants=True)])
        assert [(g.subject_id, g.subject_name, g.include_descendants, g.level) for g in saved] == [
            ("100", "平台部", True, "edit")
        ]
        rows = sqlite_session.scalars(sa.select(ResourceGrant).where(ResourceGrant.resource_id == resource.id)).all()
        assert [(row.resource_type, row.level) for row in rows] == [("agent", "edit")]
        audit = sqlite_session.scalars(sa.select(ResourceGrantAudit)).one()
        assert audit.resource_type == "agent"
        assert json.loads(audit.detail)["after"][0]["subject_id"] == "100"

    @pytest.mark.parametrize("resource_type", [ResourceType.APP, ResourceType.SKILL])
    def test_apps_and_skills_are_granted_the_same_way(self, sqlite_session: Session, resource_type):
        if resource_type is ResourceType.APP:
            resource_id = make_app(sqlite_session, created_by=ME, mode="workflow")
        else:
            resource_id = make_skill(sqlite_session, created_by=ME)
        sqlite_session.commit()
        resource = grants.load_resource(sqlite_session, TENANT, resource_type, resource_id)
        assert resource is not None
        (saved,) = _replace(sqlite_session, resource, [_org(level="view")])
        assert saved.level == "view"
        assert grants.view(sqlite_session, resource, account_id=ME, identity=make_identity())["grants"][0]["level"] == (
            "view"
        )

    def test_grantees_cannot_manage_even_with_edit(self, sqlite_session: Session):
        resource = _agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, resource.id, level=GrantLevel.EDIT)
        sqlite_session.commit()
        with pytest.raises(grants.GrantError) as caught:
            _replace(sqlite_session, resource, [_org()])
        assert caught.value.status == 403

    def test_without_the_grant_function_agent_access_is_not_managed(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        no_grant = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:grant"})
        with pytest.raises(grants.GrantError) as caught:
            grants.view(sqlite_session, resource, account_id=ME, identity=no_grant)
        assert caught.value.status == 403

    def test_a_stale_version_is_refused(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        _replace(sqlite_session, resource, [_org()])
        with pytest.raises(grants.GrantError) as caught:
            _replace(sqlite_session, resource, [], version=grants.version([]))
        assert caught.value.status == 412

    def test_changing_a_level_changes_the_version(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        _replace(sqlite_session, resource, [_org(level="view")])
        before = grants.version(grants.current(sqlite_session, resource))
        _replace(sqlite_session, resource, [_org(level="edit")])
        assert grants.version(grants.current(sqlite_session, resource)) != before

    def test_subjects_outside_the_grantors_scope_are_refused(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        outsider = {"subject_type": "user", "subject_id": "3003", "level": "view"}
        with pytest.raises(grants.GrantError) as caught:
            _replace(sqlite_session, resource, [outsider])
        assert caught.value.code == "subject_out_of_scope"

    def test_people_in_scope_are_named_from_the_directory(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        person = {"subject_type": "user", "subject_id": "2002", "level": "view"}
        (saved,) = _replace(sqlite_session, resource, [person])
        assert saved.subject_name == "李四"

    def test_a_past_expiry_on_a_new_row_is_refused(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        past = (naive_utc_now() - timedelta(days=1)).isoformat()
        with pytest.raises(grants.GrantError) as caught:
            _replace(sqlite_session, resource, [_org(expires_at=past)])
        assert caught.value.status == 400

    def test_a_lapsed_row_left_as_it_was_does_not_block_the_save(self, sqlite_session: Session):
        resource = _agent(sqlite_session)
        lapsed = naive_utc_now().replace(microsecond=0) - timedelta(days=1)
        grant(sqlite_session, resource.id, subject_id="2002", expires_at=lapsed)
        sqlite_session.commit()
        kept = {"subject_type": "user", "subject_id": "2002", "level": "view", "expires_at": lapsed.isoformat()}
        saved = _replace(sqlite_session, resource, [kept, _org()])
        assert {g.subject_id for g in saved} == {"100", "2002"}
