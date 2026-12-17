"""Private DTOs for persistent Execution Binding lifecycle operations."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator


# [staffos] Per-sandbox overrides carried down from a Managed Agents Environment.
#
# Optional throughout, and every unset field means "use whatever the sandbox backend's
# deployment defaults are". A caller that knows nothing about this -- which is every caller
# outside the Managed Agents surface -- sends nothing and gets exactly what it got before.
#
# Carries only what a backend can act on at create time. The four container fields are handed
# to the sandbox runtime; setup_script is run inside the sandbox once it answers, so it lives
# here too even though it is not part of the container's shape. An Environment's declared
# egress does NOT: it is enforced by the shared proxy rather than per-container
# (docs/staffos/managed-agents-comparison.md §5.6), so sending it would imply a control that
# does not exist.
class SandboxSpec(BaseModel):
    image: str | None = Field(default=None, min_length=1)
    memory_mb: int | None = Field(default=None, gt=0)
    cpus: float | None = Field(default=None, gt=0)
    pids_limit: int | None = Field(default=None, gt=0)
    setup_script: str | None = Field(default=None, min_length=1)

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class CreateExecutionBindingRequest(BaseModel):
    tenant_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    binding_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    existing_workspace_ref: str | None = None
    home_snapshot_ref: str | None = Field(default=None, min_length=1)
    # [staffos] See SandboxSpec. Absent is the only value any existing caller sends.
    sandbox_spec: SandboxSpec | None = None

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class CreateExecutionBindingResponse(BaseModel):
    binding_ref: str = Field(min_length=1)
    workspace_ref: str = Field(min_length=1)

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class DestroyExecutionBindingRequest(BaseModel):
    binding_ref: str = Field(min_length=1)
    destroy_workspace: bool
    workspace_ref: str | None = None

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_workspace_ref(self) -> "DestroyExecutionBindingRequest":
        if self.destroy_workspace and not self.workspace_ref:
            raise ValueError("workspace_ref is required when destroy_workspace is true")
        return self


__all__ = [
    "CreateExecutionBindingRequest",
    "CreateExecutionBindingResponse",
    "DestroyExecutionBindingRequest",
]
