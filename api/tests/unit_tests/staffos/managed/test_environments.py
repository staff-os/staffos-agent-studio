"""What a tenant may declare about a sandbox, and what happens when it declares too much.

The rules under test are deployment policy, so every case that involves policy sets it here
rather than relying on whatever the running configuration happens to be. That is also the point
of the last group: the shipped default is an *empty* policy, and an empty policy must mean
"unrestricted", not "everything refused" -- otherwise upgrading a deployment that changed no
configuration breaks every environment on it.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from staffos.managed.api_service import ManagedEnvironmentsApi
from staffos.managed.environment_spec import MAX_SETUP_SCRIPT_BYTES
from staffos.managed.errors import (
    EgressHostNotAllowedError,
    EnvironmentNotFoundError,
    ImageNotAllowedError,
    InvalidEnvironmentError,
)

TENANT = str(uuid4())


@pytest.fixture
def policy(monkeypatch: pytest.MonkeyPatch):
    """Set this deployment's image and egress policy for one test."""

    def apply(*, images: str = "", hosts: str = "") -> None:
        from configs import dify_config

        monkeypatch.setattr(dify_config, "STAFFOS_SANDBOX_IMAGE_ALLOWLIST", images, raising=False)
        monkeypatch.setattr(dify_config, "STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS", hosts, raising=False)

    return apply


def _create(**kwargs) -> dict:
    return ManagedEnvironmentsApi.create(tenant_id=TENANT, **kwargs)


# --------------------------------------------------------------------- shape


@pytest.mark.usefixtures("sqlite_session")
def test_an_environment_stores_the_validated_document_not_the_submitted_one(policy) -> None:
    """A later read has to show what will actually be built, not what somebody typed."""
    policy(hosts=".github.com")

    created = _create(name="build", config={"networking": {"allowed_hosts": ["  API.GitHub.com  ", "api.github.com"]}})

    assert created["config"]["networking"]["allowed_hosts"] == ["api.github.com"]
    # Defaults are filled in, so a client never has to guess what an absent field meant.
    assert created["config"]["type"] == "container"
    assert created["config"]["networking"]["type"] == "limited"


@pytest.mark.usefixtures("sqlite_session")
def test_an_unknown_field_is_refused_rather_than_ignored() -> None:
    """Silently dropping it produces an environment that reads as configured and runs as default."""
    with pytest.raises(InvalidEnvironmentError):
        _create(name="typo", config={"networkng": {"allowed_hosts": []}})


@pytest.mark.usefixtures("sqlite_session")
def test_a_setup_script_has_a_ceiling() -> None:
    with pytest.raises(InvalidEnvironmentError):
        _create(name="huge", config={"setup_script": "x" * (MAX_SETUP_SCRIPT_BYTES + 1)})


@pytest.mark.usefixtures("sqlite_session")
def test_resource_limits_are_bounded() -> None:
    with pytest.raises(InvalidEnvironmentError):
        _create(name="greedy", config={"resources": {"memory_mb": 1}})


# -------------------------------------------------------------------- policy


@pytest.mark.usefixtures("sqlite_session")
def test_an_image_outside_the_registered_set_is_refused(policy) -> None:
    """Naming any image ref means running any container on the host's Docker daemon."""
    policy(images="staffos/sandbox:1.0")

    with pytest.raises(ImageNotAllowedError):
        _create(name="byoc", config={"image": "attacker/whatever:latest"})

    allowed = _create(name="fine", config={"image": "staffos/sandbox:1.0"})
    assert allowed["config"]["image"] == "staffos/sandbox:1.0"


@pytest.mark.usefixtures("sqlite_session")
def test_naming_an_image_where_none_are_registered_is_refused(policy) -> None:
    policy(images="")

    with pytest.raises(ImageNotAllowedError):
        _create(name="nope", config={"image": "staffos/sandbox:1.0"})

    # But an environment that names none still works -- it runs on the deployment default.
    assert _create(name="default-image", config={})["config"]["image"] is None


@pytest.mark.usefixtures("sqlite_session")
def test_a_host_the_deployment_would_never_let_out_is_refused_at_write_time(policy) -> None:
    """Otherwise it surfaces as a timeout inside an agent run an hour later."""
    policy(hosts=".github.com,pypi.org")

    with pytest.raises(EgressHostNotAllowedError):
        _create(name="wide", config={"networking": {"allowed_hosts": ["api.github.com", "evil.example.com"]}})


@pytest.mark.usefixtures("sqlite_session")
def test_a_subdomain_of_an_allowed_suffix_is_accepted(policy) -> None:
    """The global set is Squid dstdomain syntax; a leading dot covers everything under it."""
    policy(hosts=".github.com")

    created = _create(name="sub", config={"networking": {"allowed_hosts": ["api.github.com", "github.com"]}})

    assert created["config"]["networking"]["allowed_hosts"] == ["api.github.com", "github.com"]


@pytest.mark.usefixtures("sqlite_session")
def test_an_empty_global_policy_restricts_nothing(policy) -> None:
    """The shipped default. Reading it as "refuse everything" breaks every existing deployment."""
    policy(hosts="")

    created = _create(name="open", config={"networking": {"allowed_hosts": ["anything.example.com"]}})

    assert created["config"]["networking"]["allowed_hosts"] == ["anything.example.com"]


# -------------------------------------------------------------------- update


@pytest.mark.usefixtures("sqlite_session")
def test_an_update_revalidates_the_whole_spec_against_current_policy(policy) -> None:
    """Policy moves; the first write after it moved is where an environment finds out."""
    policy(images="staffos/sandbox:1.0")
    created = _create(name="pinned", config={"image": "staffos/sandbox:1.0"})

    policy(images="staffos/sandbox:2.0")
    with pytest.raises(ImageNotAllowedError):
        ManagedEnvironmentsApi.update(
            tenant_id=TENANT,
            environment_id=created["id"],
            description="just a description change",
            config=created["config"],
        )


@pytest.mark.usefixtures("sqlite_session")
def test_an_update_replaces_the_config_rather_than_merging_it(policy) -> None:
    """A merge makes "remove this field" unexpressible."""
    policy(hosts=".github.com")
    created = _create(name="two", config={"networking": {"allowed_hosts": ["api.github.com"]}})

    updated = ManagedEnvironmentsApi.update(tenant_id=TENANT, environment_id=created["id"], config={})

    assert updated["config"]["networking"]["allowed_hosts"] == []


# ------------------------------------------------------------------ lifecycle


@pytest.mark.usefixtures("sqlite_session")
def test_a_retired_environment_still_reads_but_starts_nothing_new() -> None:
    from staffos.managed.environment_service import ManagedEnvironmentService

    created = _create(name="retired")
    ManagedEnvironmentsApi.archive(tenant_id=TENANT, environment_id=created["id"])

    # Still readable: sessions that ran on it name it, and a dangling id explains nothing.
    assert ManagedEnvironmentsApi.get(tenant_id=TENANT, environment_id=created["id"])["archived_at"] is not None

    from core.db.session_factory import session_factory

    with session_factory.create_session() as session:
        with pytest.raises(EnvironmentNotFoundError):
            ManagedEnvironmentService.get_for_session(session=session, tenant_id=TENANT, environment_id=created["id"])


@pytest.mark.usefixtures("sqlite_session")
def test_listing_hides_retired_environments_unless_asked() -> None:
    kept = _create(name="kept")
    gone = _create(name="gone")
    ManagedEnvironmentsApi.archive(tenant_id=TENANT, environment_id=gone["id"])

    default = ManagedEnvironmentsApi.list(tenant_id=TENANT)
    assert [row["id"] for row in default["data"]] == [kept["id"]]

    everything = ManagedEnvironmentsApi.list(tenant_id=TENANT, include_archived=True)
    assert {row["id"] for row in everything["data"]} == {kept["id"], gone["id"]}


@pytest.mark.usefixtures("sqlite_session")
def test_reading_another_tenants_environment_is_a_404() -> None:
    created = _create(name="mine")

    with pytest.raises(EnvironmentNotFoundError):
        ManagedEnvironmentsApi.get(tenant_id=str(uuid4()), environment_id=created["id"])


# ---------------------------------------------------------- session binding


def test_a_session_cannot_be_created_against_an_environment_that_is_not_there(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reported from create, not from a session.error minutes later on a stream nobody watches."""
    import sqlalchemy as sa

    from models.agent import Agent, AgentConfigSnapshot, AgentKind, AgentScope, AgentSource, AgentStatus
    from models.agent_config_entities import AgentSoulConfig
    from staffos.managed.api_service import ManagedAgentsApi

    monkeypatch.setattr("staffos.managed.api_service.dispatch_turn", lambda **_: None)

    from datetime import UTC, datetime

    now = datetime.now(UTC).replace(tzinfo=None)
    agent_id = str(uuid4())
    snapshot_id = str(uuid4())
    sqlite_session.execute(
        sa.insert(AgentConfigSnapshot).values(
            id=snapshot_id,
            tenant_id=TENANT,
            agent_id=agent_id,
            version=1,
            config_snapshot=AgentSoulConfig(),
            created_at=now,
            updated_at=now,
        )
    )
    sqlite_session.execute(
        sa.insert(Agent).values(
            id=agent_id,
            tenant_id=TENANT,
            name=f"env-agent-{agent_id[:8]}",
            description="",
            role="",
            agent_kind=AgentKind.DIFY_AGENT,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
            active_config_snapshot_id=snapshot_id,
            active_config_has_model=True,
            active_config_is_published=True,
            status=AgentStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )
    )
    sqlite_session.commit()

    with pytest.raises(EnvironmentNotFoundError):
        ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, environment_id=str(uuid4()))

    environment = _create(name="real")
    created = ManagedAgentsApi.create_session(tenant_id=TENANT, agent_id=agent_id, environment_id=environment["id"])
    assert created["environment_id"] == environment["id"]


# -------------------------------------------------------------------- policy


def test_the_policy_endpoint_reports_what_the_validator_will_enforce(policy) -> None:
    """The editor and the validator must not be able to disagree about what is allowed.

    Both read the same two settings through the same parser, which is the point: a console that
    parsed the raw string itself could offer an image the validator then refuses.
    """
    policy(images="Sandbox:1, sandbox:2", hosts=".github.com pypi.org")

    reported = ManagedEnvironmentsApi.policy()

    # Lower-cased and split the way `_check_image` and `_check_hosts` do it.
    assert reported["images"] == ["sandbox:1", "sandbox:2"]
    assert reported["egress_allowed_hosts"] == [".github.com", "pypi.org"]


def test_an_unrestricted_deployment_reports_empty_lists_rather_than_omitting_them(policy) -> None:
    """Empty means "no policy configured", which is the shipped default and means unrestricted.

    Absent keys would let a client read it as "not reported" and fall back to guessing, so the
    two states stay distinguishable by the list being present and empty.
    """
    policy()

    reported = ManagedEnvironmentsApi.policy()

    assert reported["images"] == []
    assert reported["egress_allowed_hosts"] == []


def test_the_policy_carries_the_bounds_an_editor_needs_to_stop_somebody_early() -> None:
    reported = ManagedEnvironmentsApi.policy()

    assert reported["max_setup_script_bytes"] == MAX_SETUP_SCRIPT_BYTES
    assert reported["max_allowed_hosts"] > 0
