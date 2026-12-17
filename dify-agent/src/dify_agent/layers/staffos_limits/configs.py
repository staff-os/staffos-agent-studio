"""[staffos] Client-safe config of the run-limits layer, as the API sends it."""

from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StaffOSLimitsLayerConfig(BaseModel):
    """What one turn is held to. ``None`` means no limit of that kind beyond the runtime's own."""

    max_steps: int | None = Field(default=None, ge=1)
    max_tool_calls: int | None = Field(default=None, ge=1)
    max_total_tokens: int | None = Field(default=None, ge=1)
    max_duration_seconds: int | None = Field(default=None, ge=1)
    loop_warn_threshold: int = Field(default=3, ge=1)
    loop_stop_threshold: int = Field(default=6, ge=2)

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _thresholds_in_order(self) -> Self:
        if self.loop_stop_threshold <= self.loop_warn_threshold:
            raise ValueError("loop_stop_threshold must be greater than loop_warn_threshold")
        return self


__all__ = ["StaffOSLimitsLayerConfig"]
