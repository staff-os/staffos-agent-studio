"""登录态工作空间管理：平台管理员可查看全部空间，成员权限只在各自空间内生效。"""

from dataclasses import dataclass
from typing import Protocol

from machinery.context import RequestContext
from services.errors.workspace import WorkspaceManagementDeniedError, WorkSpaceNotAllowedCreateError
from services.workspace.provisioning_service import (
    WorkspaceCreationPolicy,
    WorkspaceProvisioningService,
)


@dataclass(frozen=True)
class ManagedWorkspace:
    id: str
    name: str
    current: bool
    can_switch: bool
    can_edit: bool
    can_delete: bool


@dataclass(frozen=True)
class WorkspaceManagementOverview:
    workspaces: tuple[ManagedWorkspace, ...]
    is_platform_admin: bool
    can_create: bool


class ConsoleWorkspaceStore(Protocol):
    def management_overview(self, context: RequestContext) -> WorkspaceManagementOverview:
        """读取账号与成员权限；仅平台管理员能读取未加入的空间，不产生成员关联。"""
        ...

    def rename_managed(self, context: RequestContext, workspace_id: str, name: str) -> None:
        """锁定空间后重新验证权限并改名；拒绝不存在、已删除或无权限的目标。"""
        ...

    def delete_managed(self, context: RequestContext, workspace_id: str) -> None:
        """锁定空间并检查权限、当前空间与业务资源；禁用空空间并移除成员，失败时回滚。"""
        ...


class ConsoleWorkspaceManagementService:
    def __init__(
        self,
        *,
        store: ConsoleWorkspaceStore,
        provisioning: WorkspaceProvisioningService,
        policy: WorkspaceCreationPolicy,
    ) -> None:
        self._store = store
        self._provisioning = provisioning
        self._policy = policy

    def overview(self, context: RequestContext) -> WorkspaceManagementOverview:
        """输入已认证身份，返回可见空间和创建能力；查询不改变成员或当前空间。"""
        overview = self._store.management_overview(context)
        return WorkspaceManagementOverview(
            workspaces=overview.workspaces,
            is_platform_admin=overview.is_platform_admin,
            can_create=overview.can_create
            and (overview.is_platform_admin or self._policy.is_workspace_creation_allowed()),
        )

    def create(self, context: RequestContext, name: str) -> None:
        """管理员创建受部署开关限制，平台管理员可直接创建；均遵守许可配额并成为所有者。"""
        overview = self._store.management_overview(context)
        if not overview.can_create:
            raise WorkspaceManagementDeniedError()
        if not overview.is_platform_admin and not self._policy.is_workspace_creation_allowed():
            raise WorkSpaceNotAllowedCreateError()
        self._provisioning.create_managed_workspace(context.account_id, name=name)

    def rename(self, context: RequestContext, workspace_id: str, name: str) -> None:
        """已认证账号提交有效名称；存储层原子校验目标权限，成功只修改名称。"""
        self._store.rename_managed(context, workspace_id, name)

    def delete(self, context: RequestContext, workspace_id: str) -> None:
        """已认证账号删除非当前空空间；失败不修改空间，成功后原成员不再可访问。"""
        self._store.delete_managed(context, workspace_id)
