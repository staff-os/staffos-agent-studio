from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import create_autospec
from uuid import UUID

import pytest
from flask import Flask
from pydantic import ValidationError
from werkzeug.exceptions import Conflict, Forbidden

from controllers.console.workspace import workspace as controller
from machinery.context import RequestContext
from services.errors.workspace import WorkspaceDeletionBlockedError, WorkspaceManagementDeniedError
from services.workspace.console_management_service import (
    ConsoleWorkspaceManagementService,
    ManagedWorkspace,
    WorkspaceManagementOverview,
)

CONTEXT = RequestContext("test", None, "account", "workspace")
TARGET = UUID("00000000-0000-0000-0000-000000000001")


@pytest.fixture
def management(monkeypatch: pytest.MonkeyPatch):
    service = create_autospec(ConsoleWorkspaceManagementService, instance=True)
    monkeypatch.setattr(
        controller,
        "application_services",
        lambda: SimpleNamespace(
            workspaces=SimpleNamespace(console_management=service),
        ),
    )
    return service


def test_management_response_preserves_server_permissions(management) -> None:
    management.overview.return_value = WorkspaceManagementOverview(
        (ManagedWorkspace(str(TARGET), "Workspace", False, False, True, True),),
        True,
        True,
    )
    result = unwrap(controller.WorkspaceManagementApi.get)(controller.WorkspaceManagementApi(), CONTEXT)
    assert result == {
        "is_platform_admin": True,
        "can_create": True,
        "workspaces": [
            {
                "id": str(TARGET),
                "name": "Workspace",
                "current": False,
                "can_switch": False,
                "can_edit": True,
                "can_delete": True,
            }
        ],
    }


def test_create_and_rename_trim_names(app: Flask, management) -> None:
    with app.test_request_context(json={"name": "  New workspace  "}):
        result, status = unwrap(controller.WorkspaceManagementApi.post)(controller.WorkspaceManagementApi(), CONTEXT)
        assert status == 201
        assert result == {"result": "success"}
        management.create.assert_called_once_with(CONTEXT, "New workspace")
        unwrap(controller.ManagedWorkspaceApi.patch)(controller.ManagedWorkspaceApi(), CONTEXT, TARGET)
        management.rename.assert_called_once_with(CONTEXT, str(TARGET), "New workspace")


@pytest.mark.parametrize("name", ["", "   ", "x" * 256])
def test_invalid_names_do_not_reach_service(app: Flask, management, name: str) -> None:
    with app.test_request_context(json={"name": name}), pytest.raises(ValidationError):
        unwrap(controller.WorkspaceManagementApi.post)(controller.WorkspaceManagementApi(), CONTEXT)
    management.create.assert_not_called()


def test_deletion_denial_and_conflict_are_not_reported_as_success(management) -> None:
    management.delete.side_effect = WorkspaceManagementDeniedError()
    with pytest.raises(Forbidden):
        unwrap(controller.ManagedWorkspaceApi.delete)(controller.ManagedWorkspaceApi(), CONTEXT, TARGET)
    management.delete.side_effect = WorkspaceDeletionBlockedError("Workspace is not empty")
    with pytest.raises(Conflict, match="Workspace is not empty"):
        unwrap(controller.ManagedWorkspaceApi.delete)(controller.ManagedWorkspaceApi(), CONTEXT, TARGET)
    management.delete.side_effect = None
    assert unwrap(controller.ManagedWorkspaceApi.delete)(controller.ManagedWorkspaceApi(), CONTEXT, TARGET) == ("", 204)
