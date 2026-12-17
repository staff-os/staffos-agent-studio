"""What a tenant may declare about a sandbox, and what a deployment will actually honour.

Two separate questions, deliberately kept apart.

**Shape** is what these models answer: the field names are Claude Managed Agents' vocabulary
(``type``, ``image``, ``setup_script``, ``networking.allowed_hosts``,
``allow_package_managers``, ``allow_mcp_servers``) so an integration written against that
product reads the same document here. Shape is stable and lives with the code.

**Policy** is what ``validate_against_deployment`` answers: which images exist on this host,
which hosts this deployment's egress proxy will let out at all. Policy is configuration, read
at write time, and an operator changes it without a migration.

The one rule worth stating on its own is the egress subset check. §5.6 of the design decided
that the single shared Squid stays the only enforcement point, so an environment's
``allowed_hosts`` is a *declaration*, not a control: it narrows nothing by itself. What it does
do is fail loudly at creation when somebody declares a host the deployment will never let out,
which is the difference between finding out at write time and finding out from a timeout inside
an agent run an hour later. Accepting a superset would make the field a lie in the one direction
that matters -- an operator reading the environment would believe that host is reachable.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: A setup script is run once at sandbox creation, so a runaway one costs a cold start on every
#: session created against the environment. The ceiling is on the text rather than the runtime
#: because the runtime limit belongs to whoever executes it.
MAX_SETUP_SCRIPT_BYTES = 64 * 1024

#: Bounds one environment's declaration. Not a security control -- the enforcement point is the
#: proxy -- but an unbounded list is a row that becomes unreadable and a check that gets slow.
MAX_ALLOWED_HOSTS = 200


class EnvironmentSpecError(ValueError):
    """A declaration this deployment will not accept. Surfaces as 400."""

    def __init__(self, message: str, *, reason: str = "invalid_environment") -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


class NetworkingSpec(BaseModel):
    """Declared egress. See the module docstring on why this declares rather than enforces."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["unrestricted", "limited"] = "limited"
    allowed_hosts: list[str] = Field(default_factory=list, max_length=MAX_ALLOWED_HOSTS)
    allow_package_managers: bool = True
    allow_mcp_servers: bool = False

    @field_validator("allowed_hosts")
    @classmethod
    def _normalise(cls, hosts: list[str]) -> list[str]:
        """Lower-case, strip, drop blanks and duplicates, keep the order the author wrote.

        Normalising on the way in rather than on every comparison means the subset check, the
        audit trail and whatever renders an ACL later all read the same strings. Order is kept
        because it is the author's, and reordering a list somebody wrote makes diffs lie.
        """
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in hosts:
            host = raw.strip().lower().lstrip("*")
            if not host or host in seen:
                continue
            seen.add(host)
            cleaned.append(host)
        return cleaned


class ResourceSpec(BaseModel):
    """Per-sandbox limits. Absent means "use the deployment default", never "unlimited"."""

    model_config = ConfigDict(extra="forbid")

    memory_mb: Annotated[int, Field(ge=256, le=65536)] | None = None
    cpus: Annotated[float, Field(gt=0, le=64)] | None = None
    pids_limit: Annotated[int, Field(ge=64, le=16384)] | None = None


class EnvironmentSpec(BaseModel):
    """The whole declaration.

    ``extra="forbid"`` throughout on purpose: a typo'd field name that is silently accepted
    produces an environment that reads as configured and behaves as default, which is the
    failure mode hardest to see from the outside.
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["container"] = "container"
    image: str | None = None
    setup_script: str | None = None
    networking: NetworkingSpec = Field(default_factory=NetworkingSpec)
    resources: ResourceSpec = Field(default_factory=ResourceSpec)

    @field_validator("setup_script")
    @classmethod
    def _bounded(cls, script: str | None) -> str | None:
        if script is None:
            return None
        if len(script.encode()) > MAX_SETUP_SCRIPT_BYTES:
            raise ValueError(f"setup_script exceeds {MAX_SETUP_SCRIPT_BYTES} bytes")
        return script


def parse_spec(raw: dict | None) -> EnvironmentSpec:
    """Turn a caller's document into a spec, reporting the field that was wrong."""
    try:
        return EnvironmentSpec.model_validate(raw or {})
    except ValueError as exc:
        raise EnvironmentSpecError(str(exc)) from exc


def validate_against_deployment(spec: EnvironmentSpec) -> EnvironmentSpec:
    """Refuse a declaration this deployment cannot honour.

    Runs at write time rather than at sandbox-creation time, so the caller learns about a bad
    image or an unreachable host from the request that made the mistake instead of from a
    session that will not start.
    """
    from configs import dify_config

    _check_image(spec.image, dify_config.STAFFOS_SANDBOX_IMAGE_ALLOWLIST)
    _check_hosts(spec.networking, dify_config.STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS)
    return spec


def _check_image(image: str | None, allowlist: str) -> None:
    """Images are operator-registered, never caller-supplied.

    An environment that could name any image ref is an environment that can run any code the
    tenant can push to a registry, on the host's Docker daemon. The allowlist is the boundary
    between "choose from what operations built" and "bring your own container".
    """
    if image is None:
        return
    allowed = parse_host_list(allowlist)
    if not allowed:
        raise EnvironmentSpecError(
            "this deployment has registered no sandbox images, so an environment cannot name one",
            reason="image_not_allowed",
        )
    if image.strip().lower() not in allowed:
        raise EnvironmentSpecError(
            f"image {image!r} is not one of this deployment's registered sandbox images",
            reason="image_not_allowed",
        )


def _check_hosts(networking: NetworkingSpec, global_allowlist: str) -> None:
    """An environment's allowed_hosts must be a subset of what the deployment lets out.

    An empty global set means the deployment has not restricted egress at all, which is the
    shipped default and where every existing deployment sits. There is nothing to be a subset
    of, so nothing is checked -- turning "no policy configured" into "everything is refused"
    would break every environment on an upgrade that changed no configuration.
    """
    allowed = parse_host_list(global_allowlist)
    if not allowed:
        return
    outside = [host for host in networking.allowed_hosts if not _covered_by(host, allowed)]
    if outside:
        raise EnvironmentSpecError(
            "these hosts are outside the deployment's egress allowlist and would never be "
            f"reachable: {', '.join(sorted(outside))}",
            reason="host_not_allowed",
        )


def _covered_by(host: str, allowed: set[str]) -> bool:
    """Is ``host`` reachable under the deployment's set?

    A leading dot is Squid's ``dstdomain`` suffix syntax and means "this domain and everything
    under it", so the deployment allowing ``.github.com`` covers an environment declaring
    ``api.github.com``. Matching that semantics here rather than comparing strings is what keeps
    the check from rejecting declarations that would in fact work.
    """
    if host in allowed:
        return True
    return any(entry.startswith(".") and (host == entry[1:] or host.endswith(entry)) for entry in allowed)


def parse_host_list(raw: str | None) -> set[str]:
    """Split one of the deployment's comma- or whitespace-separated host settings."""
    if not raw:
        return set()
    return {token.strip().lower() for token in raw.replace(",", " ").split() if token.strip()}


__all__ = [
    "MAX_ALLOWED_HOSTS",
    "MAX_SETUP_SCRIPT_BYTES",
    "EnvironmentSpec",
    "EnvironmentSpecError",
    "NetworkingSpec",
    "ResourceSpec",
    "parse_host_list",
    "parse_spec",
    "validate_against_deployment",
]
