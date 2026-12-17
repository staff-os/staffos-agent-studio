"""Stateless application facade for Execution Binding lifecycle operations."""

from dataclasses import dataclass

from dify_agent.protocol import (
    CreateExecutionBindingRequest,
    CreateExecutionBindingResponse,
    DestroyExecutionBindingRequest,
    SandboxSpec,  # [staffos]
)
from dify_agent.runtime_backend import (
    BindingCapacityExhaustedError,
    BindingCreateError,
    BindingDestroyError,
    ExecutionBindingBackend,
    ExecutionBindingCreateSpec,
    ExecutionBindingDestroySpec,
    SandboxContainerSpec,  # [staffos]
    SharedWorkspaceUnsupportedError,
    WorkspacePreservationUnsupportedError,
)


# [staffos] Converts the wire spec into the backend-neutral one. Returns None for an absent
# spec so that "the caller said nothing" and "the caller said nothing in particular" stay the
# same thing all the way down.
def _container_spec(spec: SandboxSpec | None) -> SandboxContainerSpec | None:
    if spec is None:
        return None
    return SandboxContainerSpec(
        image=spec.image,
        memory_mb=spec.memory_mb,
        cpus=spec.cpus,
        pids_limit=spec.pids_limit,
        setup_script=spec.setup_script,
    )


class ExecutionBindingServiceError(RuntimeError):
    code: str
    message: str
    status_code: int

    def __init__(self, code: str, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(slots=True)
class ExecutionBindingService:
    backend: ExecutionBindingBackend

    async def create_binding(self, request: CreateExecutionBindingRequest) -> CreateExecutionBindingResponse:
        try:
            allocation = await self.backend.create_binding(
                ExecutionBindingCreateSpec(
                    tenant_id=request.tenant_id,
                    agent_id=request.agent_id,
                    binding_id=request.binding_id,
                    workspace_id=request.workspace_id,
                    existing_workspace_ref=request.existing_workspace_ref,
                    home_snapshot_ref=request.home_snapshot_ref,
                    # [staffos] Wire DTO to backend contract. The two mirror each other
                    # field for field, the same way the enclosing objects already do.
                    sandbox_spec=_container_spec(request.sandbox_spec),
                )
            )
        except SharedWorkspaceUnsupportedError as exc:
            raise ExecutionBindingServiceError("shared_workspace_unsupported", str(exc), status_code=409) from exc
        except BindingCapacityExhaustedError as exc:
            raise ExecutionBindingServiceError("binding_capacity_exhausted", str(exc), status_code=429) from exc
        except BindingCreateError as exc:
            raise ExecutionBindingServiceError("binding_create_failed", str(exc), status_code=502) from exc
        return CreateExecutionBindingResponse(
            binding_ref=allocation.binding_ref,
            workspace_ref=allocation.workspace_ref,
        )

    async def destroy_binding(self, request: DestroyExecutionBindingRequest) -> None:
        try:
            await self.backend.destroy_binding(
                ExecutionBindingDestroySpec(
                    binding_ref=request.binding_ref,
                    destroy_workspace=request.destroy_workspace,
                    workspace_ref=request.workspace_ref,
                )
            )
        except WorkspacePreservationUnsupportedError as exc:
            raise ExecutionBindingServiceError("workspace_preservation_unsupported", str(exc), status_code=409) from exc
        except BindingDestroyError as exc:
            raise ExecutionBindingServiceError("binding_destroy_failed", str(exc), status_code=502) from exc


__all__ = ["ExecutionBindingService", "ExecutionBindingServiceError"]
