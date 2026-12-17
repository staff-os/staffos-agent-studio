"""Account addresses, workspace roles, and the permission snapshot the console draws buttons from."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from models.account import TenantAccountJoin, TenantAccountRole
from services.rbac.contracts import (
    MyPermissionsResponse,
    ResourcePermissionSnapshot,
    WorkspacePermissionSnapshot,
)
from staffos.portal_access import filters, provisioning
from staffos.portal_access.models import ResourceType
from staffos.portal_access.policy import WORKSPACE_ADMIN_FUNCTION_CODE
from tests.unit_tests.staffos.portal_access.support import (
    ALL_AGENT_CODES,
    TENANT,
    grant,
    join,
    make_agent,
    make_app,
    make_dataset,
    make_identity,
    new_id,
)

ME = new_id()
OWNER = new_id()


class TestEmail:
    def test_the_user_name_is_the_local_part(self):
        assert provisioning.synthesised_email(make_identity(user_name="zhangsan")) == "zhangsan@staffos.invalid"

    @pytest.mark.parametrize("name", ["张三", "a b", ".lead", "trail.", ""])
    def test_names_that_cannot_be_an_address_use_the_id(self, name: str):
        assert provisioning.synthesised_email(make_identity("1001", user_name=name or " ")) == "u1001@staffos.invalid"

    def test_a_collision_moves_the_newcomer_aside(self):
        first = next(provisioning._candidate_emails("zhangsan@staffos.invalid", "1001"))
        assert first == "zhangsan.u1001@staffos.invalid"


class TestRoleSync:
    def _role(self, session: Session) -> str:
        return session.query(TenantAccountJoin.role).filter_by(account_id=ME).scalar()

    @pytest.mark.parametrize(
        ("start", "codes", "expected"),
        [
            (TenantAccountRole.EDITOR, ALL_AGENT_CODES | {WORKSPACE_ADMIN_FUNCTION_CODE}, TenantAccountRole.ADMIN),
            (TenantAccountRole.ADMIN, ALL_AGENT_CODES, TenantAccountRole.EDITOR),
            (TenantAccountRole.OWNER, ALL_AGENT_CODES, TenantAccountRole.OWNER),
        ],
    )
    def test_roles_follow_the_admin_function_but_never_touch_the_owner(
        self, sqlite_session: Session, start, codes, expected
    ):
        join(sqlite_session, ME, start)
        sqlite_session.commit()
        provisioning.sync_membership(sqlite_session, SimpleNamespace(id=ME), make_identity(codes=frozenset(codes)))  # type: ignore[arg-type]
        sqlite_session.commit()
        assert self._role(sqlite_session) == expected


@pytest.fixture
def subject(monkeypatch: pytest.MonkeyPatch):
    def as_subject(role: TenantAccountRole, identity=None) -> None:
        account = SimpleNamespace(id=ME, role=role)
        monkeypatch.setattr(filters, "_subject", lambda: (account, TENANT, identity or make_identity()))

    return as_subject


def _legacy() -> MyPermissionsResponse:
    return MyPermissionsResponse(
        workspace=WorkspacePermissionSnapshot(permission_keys=["agent.create", "app.create"]),
        agent=ResourcePermissionSnapshot(default_permission_keys=["agent.acl.edit", "agent.acl.delete"]),
        app=ResourcePermissionSnapshot(default_permission_keys=["app.acl.edit", "app.acl.delete"]),
    )


class TestPermissionSnapshot:
    def test_editors_hold_only_what_they_own_or_were_granted(self, sqlite_session: Session, subject):
        mine = make_agent(sqlite_session, created_by=ME)
        theirs = make_agent(sqlite_session, created_by=OWNER)
        sqlite_session.commit()
        subject(TenantAccountRole.EDITOR)
        result = filters._filter_my_permissions(_legacy(), tenant_id=TENANT, account_id=ME, session=sqlite_session)

        assert result.agent.default_permission_keys == []
        keys = result.agent.permission_keys_by_resource_ids([mine, theirs])
        assert "agent.acl.access_config" in keys[mine]
        assert keys[theirs] == []

    def test_creation_follows_the_function_code(self, sqlite_session: Session, subject):
        subject(TenantAccountRole.EDITOR, make_identity(codes=ALL_AGENT_CODES - {"agentstudio:agent:create"}))
        result = filters._filter_my_permissions(_legacy(), tenant_id=TENANT, account_id=ME, session=sqlite_session)
        assert result.workspace.permission_keys == ["app.create"]

    def test_admins_hold_their_function_keys_everywhere(self, sqlite_session: Session, subject):
        reader = make_identity(codes=frozenset({"agentstudio:agent:read"}))
        subject(TenantAccountRole.ADMIN, reader)
        result = filters._filter_my_permissions(_legacy(), tenant_id=TENANT, account_id=ME, session=sqlite_session)
        assert result.agent.default_permission_keys == ["agent.acl.access_point_view", "agent.acl.preview"]

    def test_app_keys_follow_ownership_and_grants(self, sqlite_session: Session, subject):
        mine = make_app(sqlite_session, created_by=ME, mode="workflow")
        granted = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        theirs = make_app(sqlite_session, created_by=OWNER, mode="workflow")
        grant(sqlite_session, granted, resource_type=ResourceType.APP)
        sqlite_session.commit()
        subject(TenantAccountRole.EDITOR)
        result = filters._filter_my_permissions(_legacy(), tenant_id=TENANT, account_id=ME, session=sqlite_session)
        keys = result.app.permission_keys_by_resource_ids([mine, granted, theirs])
        assert "app.acl.delete" in keys[mine]
        assert "app.acl.preview" in keys[granted]
        assert "app.acl.edit" not in keys[granted]
        assert keys[theirs] == []

    def test_a_batch_of_apps_is_answered_for_those_apps(self, sqlite_session: Session, subject):
        mine = make_app(sqlite_session, created_by=ME, mode="workflow")
        sqlite_session.commit()
        subject(TenantAccountRole.EDITOR)
        result = filters._filter_my_permissions(
            _legacy(),
            tenant_id=TENANT,
            account_id=ME,
            resource_type="app",
            resource_ids=[mine],
            session=sqlite_session,
        )
        assert "app.acl.edit" in result.app.permission_keys_by_resource_ids([mine])[mine]
        assert result.agent.default_permission_keys == []
        assert result.agent.overrides == []

    def test_a_batch_of_datasets_is_answered_from_grants(self, sqlite_session: Session, subject):
        mine = make_dataset(sqlite_session, created_by=OWNER, maintainer=ME)
        granted = make_dataset(sqlite_session, created_by=OWNER)
        theirs = make_dataset(sqlite_session, created_by=OWNER)
        grant(sqlite_session, granted, resource_type=ResourceType.DATASET)
        sqlite_session.commit()
        subject(TenantAccountRole.EDITOR)
        result = filters._filter_my_permissions(
            _legacy(),
            tenant_id=TENANT,
            account_id=ME,
            resource_type="dataset",
            resource_ids=[mine, granted, theirs],
            session=sqlite_session,
        )
        keys = result.dataset.permission_keys_by_resource_ids([mine, granted, theirs])
        assert "dataset.acl.delete" in keys[mine]
        assert "dataset.acl.readonly" in keys[granted]
        assert "dataset.acl.edit" not in keys[granted]
        assert keys[theirs] == []
        assert result.app.overrides == []
        assert result.app.default_permission_keys == []

    def test_admins_hold_every_app_key(self, sqlite_session: Session, subject):
        subject(TenantAccountRole.ADMIN)
        result = filters._filter_my_permissions(_legacy(), tenant_id=TENANT, account_id=ME, session=sqlite_session)
        assert "app.acl.delete" in result.app.default_permission_keys

    def test_questions_about_someone_else_are_passed_through(self, sqlite_session: Session, subject):
        subject(TenantAccountRole.EDITOR)
        legacy = _legacy()
        assert (
            filters._filter_my_permissions(legacy, tenant_id=TENANT, account_id=OWNER, session=sqlite_session) is legacy
        )


def test_member_service_projects_portal_access_grants_after_rbac_refactor(
    sqlite_session: Session,
    subject,
    rbac_domain,
    monkeypatch: pytest.MonkeyPatch,
    config_overrides,
) -> None:
    from core.db.session_factory import session_factory
    from services.rbac.contracts import RBACResourceType
    from staffos import hooks

    config_overrides(RBAC_ENABLED=False)
    join(sqlite_session, ME, TenantAccountRole.EDITOR)
    app_id = make_app(sqlite_session, created_by=OWNER)
    grant(sqlite_session, app_id, resource_type=ResourceType.APP)
    sqlite_session.commit()
    subject(TenantAccountRole.EDITOR)
    monkeypatch.setitem(hooks._filters, "rbac.my_permissions", [filters._filter_my_permissions])
    monkeypatch.setattr(session_factory, "create_session", rbac_domain.sessions)

    permissions = rbac_domain.rbac.members.permissions(TENANT, ME, app_id=app_id)
    keys = permissions.app.permission_keys_by_resource_ids([app_id])[app_id]
    assert "app.acl.preview" in keys
    assert "app.acl.edit" not in keys
    assert permissions.app.default_permission_keys == []
    assert rbac_domain.rbac.members.resource_permissions(TENANT, ME, RBACResourceType.APP, [app_id]) == {app_id: keys}
