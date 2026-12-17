"""Query-level tests for ownership scoping.

The filters are SQL, so they are exercised as SQL: rows go into the full-schema SQLite database
the unit-test conftest builds, and each test asserts on what a real SELECT returns. Mocking the
statement would test that we call SQLAlchemy, not that the right rows come back -- and the part
most likely to be wrong is the correlated EXISTS that ties an Agent to the App governing it.

The current account is stubbed at ``libs.login.current_account_with_tenant_optional``, which
``scoped_account_id`` imports inside the function body precisely so a test can replace it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.account import TenantAccountRole
from models.agent import Agent, AgentScope, AgentSource, AgentStatus
from models.model import App
from staffos import hooks
from staffos.scoping import visibility

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())
ME = str(uuid4())
COLLEAGUE = str(uuid4())
BASE_TIME = datetime(2026, 9, 8, 10, 0, 0)


def _uuid() -> str:
    return str(uuid4())


def _insert(session: Session, model: type, /, **values: object) -> None:
    session.execute(sa.insert(model.__table__).values(**values))


def _app(
    session: Session,
    name: str,
    *,
    tenant_id: str = TENANT,
    created_by: str = COLLEAGUE,
    maintainer: str | None = None,
    mode: str = "agent",
) -> str:
    app_id = _uuid()
    _insert(
        session,
        App,
        id=app_id,
        tenant_id=tenant_id,
        name=name,
        mode=mode,
        enable_site=True,
        enable_api=True,
        created_by=created_by,
        maintainer=maintainer,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return app_id


def _agent(
    session: Session,
    name: str,
    *,
    tenant_id: str = TENANT,
    created_by: str = COLLEAGUE,
    app_id: str | None = None,
) -> str:
    agent_id = _uuid()
    _insert(
        session,
        Agent,
        id=agent_id,
        tenant_id=tenant_id,
        name=name,
        description="",
        role="",
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        status=AgentStatus.ACTIVE,
        app_id=app_id,
        backing_app_id=app_id,
        created_by=created_by,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return agent_id


@pytest.fixture
def as_account(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Pretend the request is authenticated as an account holding ``role``."""

    def sign_in(account_id: str | None, role: TenantAccountRole | None) -> None:
        account = None if account_id is None else SimpleNamespace(id=account_id, role=role)
        tenant_id = None if account_id is None else TENANT
        monkeypatch.setattr(
            "libs.login.current_account_with_tenant_optional",
            lambda: (account, tenant_id),
        )

    return sign_in


@pytest.fixture
def scoping_on(config_overrides: Callable[..., None]) -> None:
    config_overrides(STAFFOS_DATA_SCOPING_ENABLED=True)


def _visible_app_names(session: Session, filters: list[Any]) -> set[str]:
    return set(session.scalars(sa.select(App.name).where(*filters)).all())


def _visible_agent_names(session: Session, stmt: Any) -> set[str]:
    return {agent.name for agent in session.scalars(stmt).all()}


class TestScopedAccountId:
    def test_no_account_means_no_scoping(self, scoping_on: None, as_account: Callable[..., None]):
        as_account(None, None)
        assert visibility.scoped_account_id() is None

    @pytest.mark.parametrize("role", [TenantAccountRole.OWNER, TenantAccountRole.ADMIN])
    def test_admins_see_the_whole_workspace(
        self, scoping_on: None, as_account: Callable[..., None], role: TenantAccountRole
    ):
        as_account(ME, role)
        assert visibility.scoped_account_id() is None

    @pytest.mark.parametrize(
        "role",
        [TenantAccountRole.EDITOR, TenantAccountRole.NORMAL, TenantAccountRole.DATASET_OPERATOR],
    )
    def test_everyone_else_is_scoped_to_themselves(
        self, scoping_on: None, as_account: Callable[..., None], role: TenantAccountRole
    ):
        as_account(ME, role)
        assert visibility.scoped_account_id() == ME

    def test_the_switch_off_means_upstream_behaviour(
        self, config_overrides: Callable[..., None], as_account: Callable[..., None]
    ):
        config_overrides(STAFFOS_DATA_SCOPING_ENABLED=False)
        as_account(ME, TenantAccountRole.EDITOR)
        assert visibility.scoped_account_id() is None

    def test_a_blank_value_reads_as_off(self, as_account: Callable[..., None]):
        # A blank line in .env would otherwise fail pydantic parsing and stop the container
        # from booting; STAFFOS_DATA_SCOPING_ENABLED has nothing to fall back to, so it is off.
        from configs.staffos import StaffOSDataScopingConfig

        assert StaffOSDataScopingConfig(STAFFOS_DATA_SCOPING_ENABLED="").STAFFOS_DATA_SCOPING_ENABLED is False
        assert StaffOSDataScopingConfig(STAFFOS_DATA_SCOPING_ENABLED="true").STAFFOS_DATA_SCOPING_ENABLED is True

    def test_enterprise_mode_alone_does_not_turn_it_on(
        self, config_overrides: Callable[..., None], as_account: Callable[..., None]
    ):
        # The one StaffOS switch that has to be written down explicitly: implying it from the
        # mode would make an upgrade look like half the workspace's apps had been deleted.
        config_overrides(
            STAFFOS_ENTERPRISE_MODE=True,
            STAFFOS_EXTENSION_ENABLED=True,
            STAFFOS_DATA_SCOPING_ENABLED=False,
        )
        as_account(ME, TenantAccountRole.EDITOR)
        assert visibility.scoped_account_id() is None


class TestAppListScoping:
    @pytest.fixture(autouse=True)
    def apps(self, sqlite_session: Session) -> None:
        _app(sqlite_session, "mine", created_by=ME)
        _app(sqlite_session, "handed-over", created_by=COLLEAGUE, maintainer=ME)
        _app(sqlite_session, "theirs", created_by=COLLEAGUE)
        _app(sqlite_session, "theirs-maintained-by-them", created_by=COLLEAGUE, maintainer=COLLEAGUE)

    def test_editor_sees_only_own_and_maintained(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        as_account(ME, TenantAccountRole.EDITOR)
        filters = hooks.apply("app.list_filters", [App.tenant_id == TENANT])
        assert _visible_app_names(sqlite_session, filters) == {"mine", "handed-over"}

    def test_admin_sees_everything(self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session):
        as_account(ME, TenantAccountRole.ADMIN)
        filters = hooks.apply("app.list_filters", [App.tenant_id == TENANT])
        assert len(_visible_app_names(sqlite_session, filters)) == 4

    def test_unauthenticated_paths_are_left_alone(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        as_account(None, None)
        filters = hooks.apply("app.list_filters", [App.tenant_id == TENANT])
        assert len(_visible_app_names(sqlite_session, filters)) == 4


class TestAppAccessScoping:
    def test_another_persons_app_reads_as_a_miss(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        app_id = _app(sqlite_session, "theirs", created_by=COLLEAGUE)
        app = sqlite_session.get(App, app_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("app.visible", app) is None

    def test_own_app_passes_through(self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session):
        app_id = _app(sqlite_session, "mine", created_by=ME)
        app = sqlite_session.get(App, app_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("app.visible", app) is app

    def test_maintained_app_passes_through(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        app_id = _app(sqlite_session, "handed-over", created_by=COLLEAGUE, maintainer=ME)
        app = sqlite_session.get(App, app_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("app.visible", app) is app

    def test_admin_keeps_reaching_everything(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        app_id = _app(sqlite_session, "theirs", created_by=COLLEAGUE)
        app = sqlite_session.get(App, app_id)
        as_account(ME, TenantAccountRole.ADMIN)
        assert hooks.apply("app.visible", app) is app


class TestAgentListScoping:
    @pytest.fixture(autouse=True)
    def agents(self, sqlite_session: Session) -> None:
        _agent(sqlite_session, "mine", created_by=ME, app_id=_app(sqlite_session, "mine-app", created_by=ME))
        # Created during a handover, or by an admin acting for someone else: the Agent row
        # carries a colleague's id while the App governing it is maintained by ME.
        _agent(
            sqlite_session,
            "governed-by-my-app",
            created_by=COLLEAGUE,
            app_id=_app(sqlite_session, "handed-over-app", created_by=COLLEAGUE, maintainer=ME),
        )
        _agent(
            sqlite_session,
            "theirs",
            created_by=COLLEAGUE,
            app_id=_app(sqlite_session, "their-app", created_by=COLLEAGUE),
        )
        _agent(sqlite_session, "other-tenant", tenant_id=OTHER_TENANT, created_by=ME)

    @staticmethod
    def _roster_stmt() -> Any:
        return sa.select(Agent).where(Agent.tenant_id == TENANT)

    def test_editor_sees_own_agents_and_agents_of_own_apps(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        as_account(ME, TenantAccountRole.EDITOR)
        stmt = hooks.apply("agent.list_stmt", self._roster_stmt())
        assert _visible_agent_names(sqlite_session, stmt) == {"mine", "governed-by-my-app"}

    def test_admin_sees_the_whole_roster(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        as_account(ME, TenantAccountRole.ADMIN)
        stmt = hooks.apply("agent.list_stmt", self._roster_stmt())
        assert _visible_agent_names(sqlite_session, stmt) == {"mine", "governed-by-my-app", "theirs"}


class TestAgentAccessScoping:
    def test_another_persons_agent_reads_as_a_miss(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        agent_id = _agent(
            sqlite_session,
            "theirs",
            created_by=COLLEAGUE,
            app_id=_app(sqlite_session, "their-app", created_by=COLLEAGUE),
        )
        agent = sqlite_session.get(Agent, agent_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("agent.visible", agent, session=sqlite_session) is None

    def test_agent_of_a_maintained_app_passes_through(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        app_id = _app(sqlite_session, "handed-over-app", created_by=COLLEAGUE, maintainer=ME)
        agent_id = _agent(sqlite_session, "governed-by-my-app", created_by=COLLEAGUE, app_id=app_id)
        agent = sqlite_session.get(Agent, agent_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("agent.visible", agent, session=sqlite_session) is agent

    def test_agent_without_a_governing_app_belongs_to_its_creator_only(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        agent_id = _agent(sqlite_session, "orphan", created_by=COLLEAGUE, app_id=None)
        agent = sqlite_session.get(Agent, agent_id)
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("agent.visible", agent, session=sqlite_session) is None

    def test_missing_agent_stays_missing(
        self, scoping_on: None, as_account: Callable[..., None], sqlite_session: Session
    ):
        as_account(ME, TenantAccountRole.EDITOR)
        assert hooks.apply("agent.visible", None, session=sqlite_session) is None
