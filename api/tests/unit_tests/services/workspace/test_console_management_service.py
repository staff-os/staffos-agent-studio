from unittest.mock import create_autospec

import pytest

from machinery.context import RequestContext
from services.errors.workspace import (
    WorkspaceManagementDeniedError,
    WorkSpaceNotAllowedCreateError,
    WorkspacesLimitExceededError,
)
from services.workspace.console_management_service import (
    ConsoleWorkspaceManagementService,
    ConsoleWorkspaceStore,
    WorkspaceManagementOverview,
)
from services.workspace.provisioning_service import (
    WorkspaceCreationPolicy,
    WorkspaceProvisioningService,
)


@pytest.mark.parametrize(
    ("platform", "manager", "enabled", "allowed"),
    [
        (True, True, False, True),
        (False, True, True, True),
        (False, True, False, False),
        (False, False, True, False),
    ],
)
def test_creation_is_authorized_from_server_identity(
    platform: bool, manager: bool, enabled: bool, allowed: bool
) -> None:
    store = create_autospec(ConsoleWorkspaceStore, instance=True)
    store.management_overview.return_value = WorkspaceManagementOverview((), platform, manager)
    policy = create_autospec(WorkspaceCreationPolicy, instance=True)
    policy.is_workspace_creation_allowed.return_value = enabled
    provisioning = create_autospec(WorkspaceProvisioningService, instance=True)
    service = ConsoleWorkspaceManagementService(store=store, provisioning=provisioning, policy=policy)
    context = RequestContext("test", None, "account", "workspace")
    assert service.overview(context).can_create is allowed
    if allowed:
        service.create(context, "New workspace")
        provisioning.create_managed_workspace.assert_called_once_with("account", name="New workspace")
        provisioning.create_managed_workspace.side_effect = WorkspacesLimitExceededError()
        with pytest.raises(WorkspacesLimitExceededError):
            service.create(context, "Beyond limit")
    else:
        with pytest.raises((WorkspaceManagementDeniedError, WorkSpaceNotAllowedCreateError)):
            service.create(context, "Denied")
        provisioning.create_managed_workspace.assert_not_called()
