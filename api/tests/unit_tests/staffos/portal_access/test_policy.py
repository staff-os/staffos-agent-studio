"""The authorization rule, exercised as SQL against the full-schema SQLite database.

keys = everything for owners and workspace admins, the keys of the best granted level for people
an unexpired grant reaches (directly, through their organization, or through an organization above
with "including everything below"), nothing otherwise; agents capped by portal-access functions.
"""

from __future__ import annotations

from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.rbac import RBACPermission, RBACResourceScope
from libs.datetime_utils import naive_utc_now
from models.account import TenantAccountRole
from models.agent import Agent, AgentScope
from models.model import App
from models.skill import Skill
from services.rbac import builtin
from staffos.portal_access import policy
from staffos.portal_access.guard import scene_key, scene_target
from staffos.portal_access.models import GrantLevel, ResourceType, SubjectType
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    grant,
    join,
    make_agent,
    make_app,
    make_identity,
    make_skill,
    new_id,
)

ME = new_id()
OWNER = new_id()


def _agent(session: Session, agent_id: str) -> Agent:
    agent = session.get(Agent, agent_id)
    assert agent is not None
    return agent


def _visible(session: Session, identity, account_id: str = ME) -> set[str]:
    stmt = sa.select(Agent.name).where(
        Agent.tenant_id == TENANT, policy.visible_agents_clause(TENANT, account_id, identity)
    )
    return set(session.scalars(stmt))


def _visible_apps(session: Session, identity=None, *, admin: bool = False) -> set[str]:
    clause = policy.visible_apps_clause(TENANT, ME, identity or make_identity(), admin=admin)
    return set(session.scalars(sa.select(App.name).where(App.tenant_id == TENANT, clause)))


def _visible_skills(session: Session) -> set[str]:
    clause = policy.visible_skills_clause(TENANT, ME, make_identity())
    return set(session.scalars(sa.select(Skill.name).where(Skill.tenant_id == TENANT, clause)))


class TestTables:
    def test_every_upstream_agent_key_has_a_function(self):
        assert list(policy.AGENT_FUNCTION_CODES) == builtin._BUILTIN_AGENT_FULL_ACCESS_KEYS

    def test_every_upstream_app_key_is_known(self):
        assert set(policy.APP_KEYS) == set(builtin._BUILTIN_APP_OWNER_KEYS)

    def test_every_agent_scene_maps_to_a_known_key(self):
        agent_scenes = [
            scene for scene in RBACPermission
            if scene.scope is RBACResourceScope.AGENT or scene is RBACPermission.AGENT_CREATE
        ]
        assert agent_scenes
        for scene in agent_scenes:
            key = scene_key(scene)
            assert key == policy.CREATE_KEY or key in policy.AGENT_FUNCTION_CODES, scene
        assert scene_key(RBACPermission.AGENT_TAG_MANAGE) is None

    def test_every_app_scene_maps_to_a_known_key(self):
        for scene in RBACPermission:
            target = scene_target(scene)
            if target is not None and target[0] is ResourceType.APP:
                assert target[1] in policy.APP_KEYS, scene
        assert scene_target(RBACPermission.APP_EDIT) == (ResourceType.APP, "app.acl.edit")
        assert scene_target(RBACPermission.APP_CREATE_AND_MANAGEMENT) is None

    def test_levels_never_include_delete_or_access_management(self):
        for resource_type, levels in policy.LEVEL_KEYS.items():
            assert levels[GrantLevel.VIEW] < levels[GrantLevel.EDIT], resource_type
            assert levels[GrantLevel.EDIT] <= policy.FULL_KEYS[resource_type]
            for key in levels[GrantLevel.EDIT]:
                assert not key.endswith(("delete", "access_config")), key
            assert policy.VIEW_KEYS[resource_type] in levels[GrantLevel.VIEW]


class TestAgentGrants:
    def test_a_staffos_identity_cannot_inherit_a_grant_from_another_provider(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER, name="portal-agent")
        grant(sqlite_session, agent_id, subject_provider="unverified", level=GrantLevel.EDIT)
        sqlite_session.commit()

        assert _visible(sqlite_session, make_identity()) == set()
        assert policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity()) == frozenset()

        grant(sqlite_session, agent_id, level=GrantLevel.VIEW)
        sqlite_session.commit()

        assert _visible(sqlite_session, make_identity()) == {"portal-agent"}
        assert policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity()) == (
            policy.LEVEL_KEYS[ResourceType.AGENT][GrantLevel.VIEW]
        )

    def test_owner_holds_every_function_without_a_grant(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=ME, name="mine")
        sqlite_session.commit()
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity())
        assert keys == policy.function_keys(make_identity())
        assert policy.ACCESS_CONFIG_KEY in keys

    def test_maintainer_of_the_agent_app_owns_it(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=OWNER, maintainer=ME)
        agent_id = make_agent(sqlite_session, created_by=OWNER, app_id=app_id)
        sqlite_session.commit()
        assert policy.allowed(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity(), "agent.acl.edit")

    def test_portal_access_functions_are_the_ceiling_even_for_owners(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=ME)
        sqlite_session.commit()
        reader = make_identity(codes=frozenset({"agentstudio:agent:read"}))
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, reader)
        assert keys == frozenset({"agent.acl.preview", "agent.acl.access_point_view"})

    def test_view_lets_a_person_look_and_try_but_not_change(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id)
        sqlite_session.commit()
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity())
        assert keys == policy.LEVEL_KEYS[ResourceType.AGENT][GrantLevel.VIEW]
        assert "agent.acl.edit" not in keys

    def test_edit_adds_changing_but_never_deleting_or_managing_access(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id, level=GrantLevel.EDIT)
        sqlite_session.commit()
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity())
        assert {"agent.acl.edit", "agent.acl.release_and_version"} <= keys
        assert "agent.acl.delete" not in keys
        assert policy.ACCESS_CONFIG_KEY not in keys

    def test_the_best_of_several_matching_grants_wins(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id, level=GrantLevel.VIEW)
        grant(sqlite_session, agent_id, subject_type=SubjectType.ORG, subject_id="100", level=GrantLevel.EDIT)
        sqlite_session.commit()
        assert policy.allowed(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity(), "agent.acl.edit")

    def test_granted_levels_are_capped_by_functions(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id, level=GrantLevel.EDIT)
        sqlite_session.commit()
        no_edit = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:edit"})
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, no_edit)
        assert "agent.acl.edit" not in keys
        assert policy.PREVIEW_KEY in keys

    def test_a_grant_to_someone_else_gives_nothing(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id, subject_id="2002")
        sqlite_session.commit()
        assert (
            policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity()) == frozenset()
        )

    def test_a_grant_on_another_resource_type_gives_nothing(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER, name="typed")
        grant(sqlite_session, agent_id, resource_type=ResourceType.SKILL)
        sqlite_session.commit()
        assert _visible(sqlite_session, make_identity()) == set()

    def test_own_organization_counts_with_or_without_descendants(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, agent_id, subject_type=SubjectType.ORG, subject_id="100")
        sqlite_session.commit()
        assert policy.allowed(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity(), policy.PREVIEW_KEY)

    def test_an_organization_above_counts_only_with_descendants(self, sqlite_session: Session):
        narrow = make_agent(sqlite_session, created_by=OWNER, name="narrow")
        wide = make_agent(sqlite_session, created_by=OWNER, name="wide")
        grant(sqlite_session, narrow, subject_type=SubjectType.ORG, subject_id="10")
        grant(sqlite_session, wide, subject_type=SubjectType.ORG, subject_id="10", include_descendants=True)
        sqlite_session.commit()
        assert _visible(sqlite_session, make_identity()) == {"wide"}

    def test_a_sibling_organization_does_not_count(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER, name="sibling")
        grant(sqlite_session, agent_id, subject_type=SubjectType.ORG, subject_id="101", include_descendants=True)
        sqlite_session.commit()
        assert _visible(sqlite_session, make_identity()) == set()

    def test_an_expired_grant_does_not_count(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER, name="expired")
        grant(sqlite_session, agent_id, expires_at=naive_utc_now() - timedelta(minutes=1))
        live = make_agent(sqlite_session, created_by=OWNER, name="live")
        grant(sqlite_session, live, expires_at=naive_utc_now() + timedelta(days=1))
        sqlite_session.commit()
        assert _visible(sqlite_session, make_identity()) == {"live"}

    def test_no_read_function_lists_nothing(self, sqlite_session: Session):
        make_agent(sqlite_session, created_by=ME, name="mine")
        sqlite_session.commit()
        no_read = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:read"})
        assert _visible(sqlite_session, no_read) == set()

    def test_workspace_admins_hold_function_keys_on_every_agent(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=OWNER)
        join(sqlite_session, ME, TenantAccountRole.ADMIN)
        sqlite_session.commit()
        keys = policy.keys_on_agent(sqlite_session, _agent(sqlite_session, agent_id), ME, make_identity())
        assert keys == policy.function_keys(make_identity())

    def test_effective_keys_enumerates_owned_and_granted(self, sqlite_session: Session):
        mine = make_agent(sqlite_session, created_by=ME)
        granted = make_agent(sqlite_session, created_by=OWNER)
        make_agent(sqlite_session, created_by=OWNER)
        grant(sqlite_session, granted)
        sqlite_session.commit()
        held = policy.effective_keys(sqlite_session, TENANT, ME, make_identity(), ResourceType.AGENT)
        assert set(held) == {mine, granted}
        assert held[granted] == policy.LEVEL_KEYS[ResourceType.AGENT][GrantLevel.VIEW]


class TestApps:
    def test_plain_apps_are_shown_to_owners_and_grantees_only(self, sqlite_session: Session):
        make_app(sqlite_session, created_by=ME, name="mine", mode="workflow")
        make_app(sqlite_session, created_by=OWNER, maintainer=ME, name="maintained", mode="workflow")
        granted = make_app(sqlite_session, created_by=OWNER, name="granted", mode="workflow")
        grant(sqlite_session, granted, resource_type=ResourceType.APP)
        make_app(sqlite_session, created_by=OWNER, name="theirs", mode="workflow")
        sqlite_session.commit()
        assert _visible_apps(sqlite_session) == {"mine", "maintained", "granted"}

    def test_admins_see_every_plain_app(self, sqlite_session: Session):
        make_app(sqlite_session, created_by=OWNER, name="theirs", mode="workflow")
        sqlite_session.commit()
        assert _visible_apps(sqlite_session, admin=True) == {"theirs"}

    def test_agent_apps_follow_their_agent(self, sqlite_session: Session):
        hidden_app = make_app(sqlite_session, created_by=OWNER, name="hidden-agent")
        make_agent(sqlite_session, created_by=OWNER, app_id=hidden_app)
        shown_app = make_app(sqlite_session, created_by=OWNER, name="shown-agent")
        shown = make_agent(sqlite_session, created_by=OWNER, app_id=shown_app)
        grant(sqlite_session, shown)
        # A grant on the Agent App itself is not how an agent is shared, and changes nothing.
        grant(sqlite_session, hidden_app, resource_type=ResourceType.APP)
        sqlite_session.commit()
        assert _visible_apps(sqlite_session) == {"shown-agent"}

    def test_workflow_only_runtime_apps_are_left_alone(self, sqlite_session: Session):
        parent = make_app(sqlite_session, created_by=OWNER, name="parent", mode="workflow")
        backing = make_app(sqlite_session, created_by=OWNER, name="runtime")
        agent_id = make_agent(sqlite_session, created_by=OWNER, app_id=parent, scope=AgentScope.WORKFLOW_ONLY)
        sqlite_session.execute(sa.update(Agent).where(Agent.id == agent_id).values(backing_app_id=backing))
        sqlite_session.commit()
        assert _visible_apps(sqlite_session) == {"runtime"}
        app = sqlite_session.get(App, backing)
        assert app is not None
        assert policy.may_view_app(sqlite_session, app, ME, make_identity())

    def test_app_keys_follow_the_level(self, sqlite_session: Session):
        viewed = make_app(sqlite_session, created_by=OWNER, name="viewed", mode="workflow")
        edited = make_app(sqlite_session, created_by=OWNER, name="edited", mode="workflow")
        mine = make_app(sqlite_session, created_by=ME, name="mine", mode="workflow")
        grant(sqlite_session, viewed, resource_type=ResourceType.APP)
        grant(sqlite_session, edited, resource_type=ResourceType.APP, level=GrantLevel.EDIT)
        sqlite_session.commit()
        held = policy.app_keys(sqlite_session, TENANT, ME, make_identity())
        assert "app.acl.edit" not in held[viewed]
        assert "app.acl.edit" in held[edited]
        assert "app.acl.delete" not in held[edited]
        assert {"app.acl.delete", "app.acl.access_config"} <= held[mine]

    def test_agent_app_keys_are_the_agents_under_app_names(self, sqlite_session: Session):
        app_id = make_app(sqlite_session, created_by=OWNER, name="agent-app")
        agent_id = make_agent(sqlite_session, created_by=OWNER, app_id=app_id)
        grant(sqlite_session, agent_id, level=GrantLevel.EDIT)
        sqlite_session.commit()
        held = policy.app_keys(sqlite_session, TENANT, ME, make_identity(), [app_id])
        assert {"app.acl.preview", "app.acl.view_layout", "app.acl.edit", "app.acl.log_and_annotation"} <= held[app_id]
        assert "app.acl.delete" not in held[app_id]


class TestSkills:
    def test_skills_are_shown_to_their_creator_and_grantees_only(self, sqlite_session: Session):
        make_skill(sqlite_session, created_by=ME, name="mine")
        granted = make_skill(sqlite_session, created_by=OWNER, name="granted")
        grant(sqlite_session, granted, resource_type=ResourceType.SKILL)
        make_skill(sqlite_session, created_by=OWNER, name="theirs")
        make_skill(sqlite_session, created_by=None, name="nobodys")
        sqlite_session.commit()
        assert _visible_skills(sqlite_session) == {"mine", "granted"}

    def test_skill_keys_follow_the_level(self, sqlite_session: Session):
        viewed = make_skill(sqlite_session, created_by=OWNER)
        edited = make_skill(sqlite_session, created_by=OWNER)
        grant(sqlite_session, viewed, resource_type=ResourceType.SKILL)
        grant(sqlite_session, edited, resource_type=ResourceType.SKILL, level=GrantLevel.EDIT)
        sqlite_session.commit()
        identity = make_identity()
        on = lambda skill_id: policy.keys_on(sqlite_session, TENANT, ME, identity, ResourceType.SKILL, skill_id)  # noqa: E731
        assert on(viewed) == frozenset({policy.SKILL_VIEW_KEY})
        assert on(edited) == frozenset({policy.SKILL_VIEW_KEY, policy.SKILL_EDIT_KEY, policy.SKILL_PUBLISH_KEY})


class TestManaging:
    def test_owners_and_admins_manage_grantees_do_not(self, sqlite_session: Session):
        mine = make_skill(sqlite_session, created_by=ME)
        granted = make_skill(sqlite_session, created_by=OWNER)
        grant(sqlite_session, granted, resource_type=ResourceType.SKILL, level=GrantLevel.EDIT)
        sqlite_session.commit()
        identity = make_identity()
        assert policy.can_manage(sqlite_session, TENANT, ME, identity, ResourceType.SKILL, mine)
        assert not policy.can_manage(sqlite_session, TENANT, ME, identity, ResourceType.SKILL, granted)
        join(sqlite_session, ME, TenantAccountRole.ADMIN)
        sqlite_session.commit()
        assert policy.can_manage(sqlite_session, TENANT, ME, identity, ResourceType.SKILL, granted)

    def test_managing_an_agent_needs_the_grant_function(self, sqlite_session: Session):
        agent_id = make_agent(sqlite_session, created_by=ME)
        sqlite_session.commit()
        no_grant = make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:grant"})
        assert not policy.can_manage(sqlite_session, TENANT, ME, no_grant, ResourceType.AGENT, agent_id)
        assert policy.can_manage(sqlite_session, TENANT, ME, make_identity(), ResourceType.AGENT, agent_id)
