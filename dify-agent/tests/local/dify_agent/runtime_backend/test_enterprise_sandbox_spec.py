"""[staffos] The optional per-sandbox spec, from the wire DTO down to the Gateway call.

A separate file from ``test_enterprise_backend.py`` because this is enterprise behaviour
grafted onto an upstream path, and keeping it here means an upstream merge conflicts over the
shared file only when it genuinely touches the same lines.

Everything here is one property: the spec is an *extension*. A caller that says nothing about
it -- which is every caller outside the Managed Agents surface -- has to produce byte-for-byte
the request it produced before the field existed. The Gateway's own tests pin the other half of
that (``staffos-sandbox-gateway/internal/gateway/spec_test.go``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import cast

import httpx2 as httpx
import pytest

from dify_agent.protocol import CreateExecutionBindingRequest, SandboxSpec
from dify_agent.runtime_backend import BindingCreateError, ExecutionBindingCreateSpec, SandboxContainerSpec
from dify_agent.runtime_backend.enterprise import EnterpriseExecutionBindingBackend
from dify_agent.server.execution_bindings import _container_spec


def _mock_http(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def create_transport(*, retries: int = 0) -> httpx.AsyncBaseTransport:
        del retries
        return transport

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", create_transport)

    def create_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
        _ = kwargs.setdefault("transport", transport)
        return original_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", create_client)


def _job_response() -> httpx.Response:
    """A finished shellctl job, in the shape ``JobResult`` actually requires."""
    return httpx.Response(
        200,
        json={
            "job_id": "job-1",
            "done": True,
            "status": "exited",
            "exit_code": 0,
            "output_path": "/tmp/output.log",
            "output": "",
            "offset": 0,
            "truncated": False,
        },
    )


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Record every create body the backend sends to the Gateway."""
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sandboxes":
            bodies.append(cast(dict[str, object], json.loads(request.content)))
            return httpx.Response(201, json={"sandboxId": "sandbox-1"})
        if request.url.path == "/proxy/v1/jobs/run":
            return _job_response()
        return httpx.Response(200, json={"job_id": "job-1"})

    _mock_http(monkeypatch, handler)
    return bodies


def _spec(**overrides: object) -> ExecutionBindingCreateSpec:
    base: dict[str, object] = {
        "tenant_id": "tenant-1",
        "agent_id": "agent-1",
        "binding_id": "binding-1",
        "workspace_id": "workspace-1",
        "existing_workspace_ref": None,
    }
    base.update(overrides)
    return ExecutionBindingCreateSpec(**base)  # type: ignore[arg-type]


def _backend() -> EnterpriseExecutionBindingBackend:
    return EnterpriseExecutionBindingBackend(gateway_endpoint="http://gateway.example", auth_token="secret")


@pytest.mark.anyio
async def test_a_binding_without_a_spec_sends_exactly_what_it_always_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(_spec())

    assert bodies == [{"tenantId": "tenant-1"}]


@pytest.mark.anyio
async def test_an_empty_spec_is_indistinguishable_from_no_spec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An Environment that declares nothing must not start sending a different request."""
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(_spec(sandbox_spec=SandboxContainerSpec()))

    assert bodies == [{"tenantId": "tenant-1"}]


@pytest.mark.anyio
async def test_a_spec_is_sent_in_the_gateways_own_vocabulary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(
        _spec(sandbox_spec=SandboxContainerSpec(image="staffos/sandbox:1.0", memory_mb=4096, cpus=2.5, pids_limit=1024))
    )

    assert bodies == [
        {
            "tenantId": "tenant-1",
            "spec": {"image": "staffos/sandbox:1.0", "memoryMb": 4096, "cpus": 2.5, "pidsLimit": 1024},
        }
    ]


@pytest.mark.anyio
async def test_only_the_fields_the_caller_set_are_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Gateway fills the rest from the deployment, which is the point of leaving them out."""
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(_spec(sandbox_spec=SandboxContainerSpec(image="staffos/sandbox:1.0")))

    assert bodies == [{"tenantId": "tenant-1", "spec": {"image": "staffos/sandbox:1.0"}}]


@pytest.mark.anyio
async def test_a_spec_survives_alongside_a_home_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restoring a Home and choosing an image are independent; asking for both must work."""
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(
        _spec(
            home_snapshot_ref="tenant-1/agent-1/home-2",
            sandbox_spec=SandboxContainerSpec(memory_mb=8192),
        )
    )

    assert bodies == [
        {
            "tenantId": "tenant-1",
            "homeSnapshotRef": "tenant-1/agent-1/home-2",
            "spec": {"memoryMb": 8192},
        }
    ]


def test_the_wire_dto_and_the_backend_contract_mirror_each_other() -> None:
    """Two types with the same fields will drift unless something reads both."""
    converted = _container_spec(SandboxSpec(image="x:1", memory_mb=512, cpus=1.5, pids_limit=256))

    assert converted == SandboxContainerSpec(image="x:1", memory_mb=512, cpus=1.5, pids_limit=256)
    # Absent stays absent all the way down, so "said nothing" never becomes "said nothing in
    # particular" somewhere in the middle.
    assert _container_spec(None) is None


def test_a_request_without_a_spec_parses_and_carries_none() -> None:
    request = CreateExecutionBindingRequest(
        tenant_id="tenant-1", agent_id="agent-1", binding_id="binding-1", workspace_id="workspace-1"
    )

    assert request.sandbox_spec is None


def test_a_spec_refuses_values_a_container_runtime_would_read_as_unlimited() -> None:
    """Zero means "no limit" to Docker, so it must not be expressible here."""
    for field in ("memory_mb", "cpus", "pids_limit"):
        with pytest.raises(ValueError):
            _ = SandboxSpec(**{field: 0})  # type: ignore[arg-type]


# ------------------------------------------------------------- setup script


def _capture_scripts(monkeypatch: pytest.MonkeyPatch, *, setup_exit_code: int = 0) -> list[str]:
    """Record every script run inside the sandbox, and let the setup one fail on request."""
    scripts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sandboxes":
            return httpx.Response(201, json={"sandboxId": "sandbox-1"})
        if request.url.path == "/proxy/v1/jobs/run":
            payload = cast(dict[str, object], json.loads(request.content))
            script = payload["script"]
            assert isinstance(script, str)
            scripts.append(script)
            # The layout script is the first one and always succeeds here; anything after it
            # is the operator's, which is the one this helper can make fail.
            if len(scripts) > 1 and setup_exit_code != 0:
                response = _job_response()
                body = cast(dict[str, object], json.loads(response.content))
                body["exit_code"] = setup_exit_code
                body["output"] = "pip: command not found"
                return httpx.Response(200, json=body)
            return _job_response()
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"job_id": "job-1"})

    _mock_http(monkeypatch, handler)
    return scripts


@pytest.mark.anyio
async def test_a_setup_script_runs_after_the_canonical_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before the layout exists there is nowhere for the script to install anything."""
    scripts = _capture_scripts(monkeypatch)

    _ = await _backend().create_binding(_spec(sandbox_spec=SandboxContainerSpec(setup_script="pip install ruff")))

    assert len(scripts) == 2
    assert "mkdir -p /home/dify" in scripts[0]
    assert "pip install ruff" in scripts[1]
    # No `set -eu` wrapped around it: the script is the operator's and its own shell options
    # are its business. stderr is still redirected, or a failure's message is lost.
    assert scripts[1].startswith("exec 2>&1\n")


@pytest.mark.anyio
async def test_a_failing_setup_script_fails_the_whole_create(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sandbox whose dependencies did not install fails later, and somewhere harder to read."""
    _ = _capture_scripts(monkeypatch, setup_exit_code=127)

    with pytest.raises(BindingCreateError) as raised:
        _ = await _backend().create_binding(_spec(sandbox_spec=SandboxContainerSpec(setup_script="pip install ruff")))

    assert "environment setup script failed" in str(raised.value)
    assert "pip: command not found" in str(raised.value)


@pytest.mark.anyio
async def test_no_setup_script_runs_nothing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    scripts = _capture_scripts(monkeypatch)

    _ = await _backend().create_binding(_spec())

    assert len(scripts) == 1


@pytest.mark.anyio
async def test_the_setup_script_is_never_sent_to_the_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Gateway builds containers; it does not run anything inside them."""
    bodies = _capture(monkeypatch)

    _ = await _backend().create_binding(
        _spec(sandbox_spec=SandboxContainerSpec(image="staffos/sandbox:1.0", setup_script="echo hi"))
    )

    assert bodies == [{"tenantId": "tenant-1", "spec": {"image": "staffos/sandbox:1.0"}}]
