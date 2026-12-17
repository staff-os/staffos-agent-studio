import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from machinery.context import RequestContext
from models.account import Account, Tenant, TenantAccountJoin, TenantAccountRole, TenantStatus
from models.knowledge_fs import KnowledgeFSControlSpace, KnowledgeFSControlSpaceState
from models.model import App
from repositories.workspace.workspace_repository import WorkspaceRepository
from services.errors.workspace import (
    WorkspaceDeletionBlockedError,
    WorkspaceManagementDeniedError,
    WorkspaceNotLinkedError,
)


@pytest.fixture
def management(sqlite_session_factory: sessionmaker[Session]) -> WorkspaceRepository:
    with sqlite_session_factory.begin() as session:
        for account_id, platform in (("root", True), ("owner", False), ("member", False)):
            account = Account(name=account_id, email=f"{account_id}@example.com", is_platform_admin=platform)
            account.id = account_id
            session.add(account)
        for workspace_id in ("home", "other", "private"):
            tenant = Tenant(name=workspace_id)
            tenant.id = workspace_id
            session.add(tenant)
        session.add_all(
            [
                TenantAccountJoin(tenant_id="home", account_id="root", role=TenantAccountRole.OWNER, current=True),
                TenantAccountJoin(tenant_id="other", account_id="owner", role=TenantAccountRole.OWNER, current=True),
                TenantAccountJoin(tenant_id="other", account_id="member", role=TenantAccountRole.NORMAL, current=True),
            ]
        )
    return WorkspaceRepository(sqlite_session_factory)


def context(account: str, workspace: str = "home") -> RequestContext:
    return RequestContext(request_id="test", trace_id=None, account_id=account, active_workspace_id=workspace)


def test_platform_admin_sees_all_without_receiving_membership(management: WorkspaceRepository) -> None:
    overview = management.management_overview(context("root"))
    assert overview.is_platform_admin
    assert overview.can_create
    assert {workspace.id for workspace in overview.workspaces} == {"home", "other", "private"}
    private = next(workspace for workspace in overview.workspaces if workspace.id == "private")
    assert private.can_edit
    assert private.can_delete
    assert not private.can_switch
    assert management.find_membership("root", "private") is None
    with pytest.raises(WorkspaceNotLinkedError):
        management.switch(account_id="root", workspace_id="private")


@pytest.mark.parametrize("account", ["owner", "member"])
def test_members_cannot_list_or_modify_other_spaces(management: WorkspaceRepository, account: str) -> None:
    actor = context(account, "other")
    overview = management.management_overview(actor)
    assert not overview.is_platform_admin
    assert [workspace.id for workspace in overview.workspaces] == ["other"]
    with pytest.raises(WorkspaceManagementDeniedError):
        management.rename_managed(actor, "private", "Stolen")
    with pytest.raises(WorkspaceManagementDeniedError):
        management.delete_managed(actor, "private")
    assert management.get("private").name == "private"


def test_member_cannot_bypass_management_through_legacy_rename(management: WorkspaceRepository) -> None:
    with pytest.raises(WorkspaceManagementDeniedError):
        management.rename(workspace_id="other", account_id="member", name="Changed")
    assert management.rename(workspace_id="other", account_id="owner", name="Renamed").name == "Renamed"


def test_delete_protects_current_and_nonempty_space(
    management: WorkspaceRepository,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(WorkspaceDeletionBlockedError):
        management.delete_managed(context("root"), "home")
    with sqlite_session_factory.begin() as session:
        session.add(App(tenant_id="other", name="Keep me", mode="chat", enable_site=True, enable_api=True))
    with pytest.raises(WorkspaceDeletionBlockedError):
        management.delete_managed(context("root"), "other")
    assert management.get("other").status == "normal"
    assert management.find_membership("member", "other") is not None


def test_delete_removes_access_and_only_target_memberships(
    management: WorkspaceRepository,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    management.delete_managed(context("root"), "other")
    with sqlite_session_factory() as session:
        assert session.get(Tenant, "other").status == TenantStatus.ARCHIVE
        assert session.scalars(select(TenantAccountJoin).where(TenantAccountJoin.tenant_id == "other")).all() == []
        assert session.scalar(select(TenantAccountJoin).where(TenantAccountJoin.tenant_id == "home")) is not None
    assert management.list_for_account("member") == ()
    with pytest.raises(WorkspaceNotLinkedError):
        management.switch(account_id="owner", workspace_id="other")
    assert {row.id for row in management.management_overview(context("root")).workspaces} == {"home", "private"}


def test_delete_keeps_independent_knowledgefs_data(
    management: WorkspaceRepository,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    with sqlite_session_factory.begin() as session:
        session.add(
            KnowledgeFSControlSpace(
                tenant_id="other",
                owner_account_id="owner",
                provisioning_key="independent-space",
                knowledge_space_id="10000000-0000-4000-8000-000000000001",
                state=KnowledgeFSControlSpaceState.ACTIVE,
            )
        )
    with pytest.raises(WorkspaceDeletionBlockedError):
        management.delete_managed(context("root"), "other")
    assert management.find_membership("owner", "other") is not None


def test_revoked_platform_permission_takes_effect(
    management: WorkspaceRepository, sqlite_session_factory: sessionmaker[Session]
) -> None:
    with sqlite_session_factory.begin() as session:
        session.get(Account, "root").is_platform_admin = False
    assert {row.id for row in management.management_overview(context("root")).workspaces} == {"home"}
    with pytest.raises(WorkspaceManagementDeniedError):
        management.rename_managed(context("root"), "private", "Denied")
