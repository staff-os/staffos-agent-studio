"""Per-Agent run limits under the deployment caps, and the layer that carries them to a run."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

import pytest
from dify_agent.protocol import RunLayerSpec
from pydantic import ValidationError

from staffos import hooks
from staffos.quality import limits


@pytest.fixture
def caps(config_overrides: Callable[..., None]) -> Callable[..., None]:
    def set_caps(**values: object) -> None:
        defaults = {
            "STAFFOS_AGENT_LIMITS_ENABLED": True,
            "STAFFOS_AGENT_MAX_STEPS_CAP": 500,
            "STAFFOS_AGENT_MAX_TOOL_CALLS_CAP": 0,
            "STAFFOS_AGENT_MAX_DURATION_CAP_SECONDS": 0,
            "STAFFOS_AGENT_LOOP_WARN_THRESHOLD": 3,
            "STAFFOS_AGENT_LOOP_STOP_THRESHOLD": 6,
        }
        config_overrides(**{**defaults, **values})

    set_caps()
    return set_caps


class TestEffective:
    def test_no_limits_of_its_own_is_the_caps(self, caps):
        caps(STAFFOS_AGENT_MAX_STEPS_CAP=80, STAFFOS_AGENT_MAX_DURATION_CAP_SECONDS=600)
        assert limits.effective(None) == {
            "max_steps": 80,
            "max_tool_calls": None,
            "max_total_tokens": None,
            "max_duration_seconds": 600,
            "loop_warn_threshold": 3,
            "loop_stop_threshold": 6,
        }

    def test_an_agent_is_held_tighter_never_looser(self, caps):
        caps(STAFFOS_AGENT_MAX_STEPS_CAP=80, STAFFOS_AGENT_MAX_TOOL_CALLS_CAP=50)
        own = limits.LimitsPayload(max_steps=200, max_tool_calls=10, max_total_tokens=50_000)
        result = limits.effective(own)
        assert (result["max_steps"], result["max_tool_calls"], result["max_total_tokens"]) == (80, 10, 50_000)

    def test_the_runtime_ceiling_is_a_cap_too(self, caps):
        caps(STAFFOS_AGENT_MAX_STEPS_CAP=10_000)
        assert limits.effective(None)["max_steps"] == limits.RUNTIME_MAX_STEPS
        assert limits.caps()["max_steps"] == limits.RUNTIME_MAX_STEPS

    @pytest.mark.parametrize(
        "values",
        [
            {"max_steps": 0},
            {"max_steps": limits.RUNTIME_MAX_STEPS + 1},
            {"max_total_tokens": 10},
            {"max_duration_seconds": 1},
        ],
    )
    def test_out_of_range_limits_are_refused(self, values):
        with pytest.raises(ValidationError):
            limits.LimitsPayload(**values)


class TestLayer:
    def test_switched_off_adds_nothing(self, caps):
        caps(STAFFOS_AGENT_LIMITS_ENABLED=False)
        layers = [RunLayerSpec(name="prompt")]
        assert limits.append_limits_layer(layers, metadata={"tenant_id": "t", "agent_id": "a"}) is layers

    def test_carries_the_agents_limits(self, caps, monkeypatch: pytest.MonkeyPatch):
        caps(STAFFOS_AGENT_MAX_STEPS_CAP=100)
        seen: list[tuple[str, str]] = []

        def own(tenant_id: str, agent_id: str) -> limits.LimitsPayload:
            seen.append((tenant_id, agent_id))
            return limits.LimitsPayload(max_steps=20, max_tool_calls=5)

        monkeypatch.setattr(limits, "_own_limits", own)
        result = limits.append_limits_layer([RunLayerSpec(name="prompt")], metadata={"tenant_id": "t", "agent_id": "a"})

        assert seen == [("t", "a")]
        assert [layer.name for layer in result] == ["prompt", limits.LAYER_NAME]
        assert result[-1].config["max_steps"] == 20
        assert result[-1].config["max_tool_calls"] == 5

    def test_a_failed_lookup_runs_with_the_caps(self, caps, monkeypatch: pytest.MonkeyPatch):
        caps(STAFFOS_AGENT_MAX_STEPS_CAP=100)

        def broken(*_: str) -> limits.LimitsPayload:
            raise RuntimeError("database down")

        monkeypatch.setattr(limits, "_own_limits", broken)
        result = limits.append_limits_layer([], metadata={"tenant_id": "t", "agent_id": "a"})
        assert result[-1].config["max_steps"] == 100

    @pytest.mark.usefixtures("caps")
    def test_no_agent_still_gets_the_guard(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(limits, "_own_limits", lambda *_: pytest.fail("no agent to look up"))
        result = limits.append_limits_layer([], metadata=None)
        assert result[-1].config["loop_stop_threshold"] == 6

    @pytest.mark.usefixtures("caps")
    def test_added_once(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(limits, "_own_limits", lambda *_: None)
        layers = [RunLayerSpec(name=limits.LAYER_NAME)]
        assert limits.append_limits_layer(layers, metadata={}) is layers

    @pytest.mark.usefixtures("caps")
    def test_the_request_builder_seam_applies_it(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(limits, "_own_limits", lambda *_: None)
        # A registry of this test's own, so the registration does not outlive it.
        monkeypatch.setattr(hooks, "_filters", defaultdict(list))
        limits.register()
        result = hooks.apply("agent_backend.run_layers", [], metadata={"tenant_id": "t", "agent_id": "a"})
        assert [layer.name for layer in result] == [limits.LAYER_NAME]
