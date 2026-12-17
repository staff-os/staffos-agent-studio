"""Query-level tests for the sandbox gateway's reverse confirmation channel.

These run against the full-schema SQLite database the unit-test conftest builds, so they exercise
the real statements. That matters more here than usual: the answer this endpoint gives is what
decides whether a container holding somebody's Home gets deleted, and a mock would agree with
whatever the query happens to do.

Rows go in through Core inserts rather than the ORM, matching the other enterprise query tests --
these models would otherwise demand every unrelated column as a constructor argument.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from controllers.staffos.sandbox_bindings import (
    STATUS_ACTIVE,
    STATUS_RETIRED,
    STATUS_UNKNOWN,
    resolve_refs,
)
from models.agent import (
    AgentConfigVersionKind,
    AgentWorkingResourceStatus,
    AgentWorkspace,
    AgentWorkspaceBinding,
    AgentWorkspaceOwnerType,
)
from staffos.managed.models import ManagedSession, ManagedSessionStatus

TENANT = str(uuid4())


def _binding(session: Session, backend_ref: str, status: AgentWorkingResourceStatus) -> None:
    session.execute(
        sa.insert(AgentWorkspaceBinding).values(
            id=str(uuid4()),
            tenant_id=TENANT,
            app_id=str(uuid4()),
            workspace_id=str(uuid4()),
            agent_id=str(uuid4()),
            agent_config_version_id=str(uuid4()),
            agent_config_version_kind=AgentConfigVersionKind.SNAPSHOT,
            backend_binding_ref=backend_ref,
            status=status,
            created_at=datetime.now(UTC).replace(tzinfo=None),
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    session.flush()


def _workspace(session: Session, backend_ref: str, status: AgentWorkingResourceStatus) -> None:
    session.execute(
        sa.insert(AgentWorkspace).values(
            id=str(uuid4()),
            tenant_id=TENANT,
            app_id=str(uuid4()),
            owner_type=AgentWorkspaceOwnerType.CONVERSATION,
            owner_id=str(uuid4()),
            owner_scope_key=str(uuid4()),
            backend_workspace_ref=backend_ref,
            status=status,
            created_at=datetime.now(UTC).replace(tzinfo=None),
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    session.flush()


def _managed_session(
    session: Session,
    *,
    status: ManagedSessionStatus,
    binding_ref: str | None = None,
    workspace_ref: str | None = None,
    archived: bool = False,
) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    session.execute(
        sa.insert(ManagedSession).values(
            id=str(uuid4()),
            tenant_id=TENANT,
            agent_id=str(uuid4()),
            agent_config_version_id=str(uuid4()),
            agent_config_version_kind="snapshot",
            status=status,
            event_seq=0,
            backend_binding_ref=binding_ref,
            backend_workspace_ref=workspace_ref,
            archived_at=now if archived else None,
            created_at=now,
            updated_at=now,
        )
    )
    session.flush()


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


class TestResolveRefs:
    def test_a_live_binding_is_active(self, session: Session):
        _binding(session, "sandbox-live", AgentWorkingResourceStatus.ACTIVE)

        assert resolve_refs(session, ["sandbox-live"]) == {"sandbox-live": STATUS_ACTIVE}

    def test_a_retired_binding_is_retired(self, session: Session):
        _binding(session, "sandbox-done", AgentWorkingResourceStatus.RETIRED)

        assert resolve_refs(session, ["sandbox-done"]) == {"sandbox-done": STATUS_RETIRED}

    # Unknown is not the same claim as retired: a sandbox created seconds ago has no row yet
    # either. The gateway only acts on it after its own idle threshold has passed.
    def test_a_ref_nothing_mentions_is_unknown(self, session: Session):
        assert resolve_refs(session, ["sandbox-never-seen"]) == {"sandbox-never-seen": STATUS_UNKNOWN}

    # The Enterprise backend allocates the Binding and its Workspace as one sandbox, so the same
    # id lands in both tables. Reading only the Binding table would report a live Workspace as
    # abandoned and delete it.
    def test_a_live_workspace_keeps_the_sandbox(self, session: Session):
        _workspace(session, "sandbox-ws", AgentWorkingResourceStatus.ACTIVE)

        assert resolve_refs(session, ["sandbox-ws"]) == {"sandbox-ws": STATUS_ACTIVE}

    def test_an_active_row_in_either_table_wins(self, session: Session):
        _binding(session, "sandbox-mixed", AgentWorkingResourceStatus.RETIRED)
        _workspace(session, "sandbox-mixed", AgentWorkingResourceStatus.ACTIVE)

        assert resolve_refs(session, ["sandbox-mixed"]) == {"sandbox-mixed": STATUS_ACTIVE}

    def test_an_active_row_wins_whichever_table_is_read_first(self, session: Session):
        _binding(session, "sandbox-mixed-2", AgentWorkingResourceStatus.ACTIVE)
        _workspace(session, "sandbox-mixed-2", AgentWorkingResourceStatus.RETIRED)

        assert resolve_refs(session, ["sandbox-mixed-2"]) == {"sandbox-mixed-2": STATUS_ACTIVE}

    def test_retired_in_both_tables_stays_retired(self, session: Session):
        _binding(session, "sandbox-gone", AgentWorkingResourceStatus.RETIRED)
        _workspace(session, "sandbox-gone", AgentWorkingResourceStatus.RETIRED)

        assert resolve_refs(session, ["sandbox-gone"]) == {"sandbox-gone": STATUS_RETIRED}

    # The gateway rejects an answer with gaps in it, because a missing ref would otherwise read
    # as unknown -- and unknown is a status it acts on.
    def test_every_requested_ref_gets_an_answer(self, session: Session):
        _binding(session, "sandbox-a", AgentWorkingResourceStatus.ACTIVE)
        _binding(session, "sandbox-b", AgentWorkingResourceStatus.RETIRED)

        refs = ["sandbox-a", "sandbox-b", "sandbox-c"]
        answer = resolve_refs(session, refs)

        assert sorted(answer) == sorted(refs)
        assert answer == {
            "sandbox-a": STATUS_ACTIVE,
            "sandbox-b": STATUS_RETIRED,
            "sandbox-c": STATUS_UNKNOWN,
        }

    def test_no_refs_is_an_empty_answer(self, session: Session):
        assert resolve_refs(session, []) == {}

    # Another tenant's rows must still answer: the gateway asks by sandbox id alone, and a ref it
    # cannot get an answer for would be reported unknown and eventually deleted.
    def test_rows_are_matched_by_ref_not_by_tenant(self, session: Session):
        other_tenant_ref = "sandbox-other-tenant"
        session.execute(
            sa.insert(AgentWorkspaceBinding).values(
                id=str(uuid4()),
                tenant_id=str(uuid4()),
                app_id=str(uuid4()),
                workspace_id=str(uuid4()),
                agent_id=str(uuid4()),
                agent_config_version_id=str(uuid4()),
                agent_config_version_kind=AgentConfigVersionKind.SNAPSHOT,
                backend_binding_ref=other_tenant_ref,
                status=AgentWorkingResourceStatus.ACTIVE,
                created_at=datetime.now(UTC).replace(tzinfo=None),
                updated_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        session.flush()

        assert resolve_refs(session, [other_tenant_ref]) == {other_tenant_ref: STATUS_ACTIVE}

    # A managed session holds a sandbox with no Binding row behind it. Until this table was
    # consulted every one of them answered unknown -- which is exactly what the gateway reclaims
    # once its idle threshold passes, so a long task that went quiet over a weekend lost its Home.
    @pytest.mark.parametrize(
        "status",
        [ManagedSessionStatus.IDLE, ManagedSessionStatus.RUNNING, ManagedSessionStatus.RESCHEDULING],
    )
    def test_a_managed_session_that_has_not_finished_keeps_its_sandbox(
        self, session: Session, status: ManagedSessionStatus
    ):
        _managed_session(session, status=status, binding_ref="sandbox-managed")

        assert resolve_refs(session, ["sandbox-managed"]) == {"sandbox-managed": STATUS_ACTIVE}

    def test_a_terminated_session_releases_its_sandbox(self, session: Session):
        _managed_session(session, status=ManagedSessionStatus.TERMINATED, binding_ref="sandbox-finished")

        assert resolve_refs(session, ["sandbox-finished"]) == {"sandbox-finished": STATUS_RETIRED}

    # Archiving is a timestamp on the record, not an end to the work: the session can still be
    # sent events, so the sandbox it would resume into has to survive.
    def test_archiving_a_session_does_not_release_its_sandbox(self, session: Session):
        _managed_session(session, status=ManagedSessionStatus.IDLE, binding_ref="sandbox-archived", archived=True)

        assert resolve_refs(session, ["sandbox-archived"]) == {"sandbox-archived": STATUS_ACTIVE}

    # The allocation couples the two refs to one physical sandbox, and the session stores both.
    # A gateway asking about either id has to get the same answer.
    def test_either_ref_of_a_managed_session_resolves(self, session: Session):
        _managed_session(
            session,
            status=ManagedSessionStatus.RUNNING,
            binding_ref="sandbox-both",
            workspace_ref="sandbox-both",
        )

        assert resolve_refs(session, ["sandbox-both"]) == {"sandbox-both": STATUS_ACTIVE}

    def test_a_session_without_a_sandbox_yet_answers_nothing_about_other_refs(self, session: Session):
        """A session created but never run has null refs, which must not match a ref being asked about."""
        _managed_session(session, status=ManagedSessionStatus.IDLE)

        assert resolve_refs(session, ["sandbox-unrelated"]) == {"sandbox-unrelated": STATUS_UNKNOWN}

    def test_a_live_session_outweighs_a_retired_binding_for_the_same_id(self, session: Session):
        """Active anywhere wins, and the managed table is just one more anywhere."""
        _binding(session, "sandbox-shared", AgentWorkingResourceStatus.RETIRED)
        _managed_session(session, status=ManagedSessionStatus.RUNNING, binding_ref="sandbox-shared")

        assert resolve_refs(session, ["sandbox-shared"]) == {"sandbox-shared": STATUS_ACTIVE}

    def test_a_terminated_session_does_not_retire_a_sandbox_an_active_binding_holds(self, session: Session):
        _binding(session, "sandbox-held", AgentWorkingResourceStatus.ACTIVE)
        _managed_session(session, status=ManagedSessionStatus.TERMINATED, binding_ref="sandbox-held")

        assert resolve_refs(session, ["sandbox-held"]) == {"sandbox-held": STATUS_ACTIVE}
