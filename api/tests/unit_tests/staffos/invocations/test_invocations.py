"""The invocation log: every run of every app read back as one list and who ran it, the portal
users the web app gate puts down, the console endpoints, the switches, and pushing upstream's
telemetry to the customer's collector."""

from __future__ import annotations

import atexit
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
import sqlalchemy as sa
from flask import Flask, Response
from sqlalchemy.orm import Session
from werkzeug.exceptions import Forbidden

from configs.staffos import StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig
from controllers.staffos import invocations_api
from enums import DeploymentEdition
from extensions import ext_staffos
from graphon.enums import WorkflowExecutionStatus
from libs.datetime_utils import naive_utc_now
from libs.login import AccountWithTenant
from models.account import Account
from models.agent import Agent, AgentKind, AgentScope, AgentSource, AgentStatus
from models.enums import (
    ConversationFromSource,
    CreatorUserRole,
    EndUserType,
    InvokeFrom,
    MessageStatus,
    WorkflowRunTriggeredFrom,
)
from models.evaluation import EvaluationRunItem
from models.model import App, AppMode, EndUser, Message
from models.workflow import WorkflowAppLog, WorkflowAppLogCreatedFrom, WorkflowRun, WorkflowType
from staffos import telemetry_export
from staffos.invocations import portal_users, query
from staffos.invocations.models import EndUserIdentity
from staffos.managed.models import ManagedSession, ManagedSessionTurn, ManagedTurnState

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())
ME = str(uuid4())


def _add(session: Session, row: object) -> None:
    session.add(row)
    session.flush()


def _app(session: Session, name: str, mode: AppMode, tenant_id: str = TENANT) -> str:
    app = App(tenant_id=tenant_id, name=name, mode=mode, enable_site=True, enable_api=True)
    _add(session, app)
    return app.id


def _account(session: Session, name: str, email: str) -> str:
    account = Account(name=name, email=email)
    account.id = str(uuid4())
    _add(session, account)
    return account.id


def _end_user(session: Session, app_id: str, session_id: str) -> str:
    end_user = EndUser(tenant_id=TENANT, app_id=app_id, type=EndUserType.BROWSER, session_id=session_id)
    _add(session, end_user)
    return end_user.id


def _message(
    session: Session,
    app_id: str,
    *,
    created_at: datetime,
    invoke_from: InvokeFrom | None = InvokeFrom.WEB_APP,
    from_source: ConversationFromSource = ConversationFromSource.API,
    account_id: str | None = None,
    end_user_id: str | None = None,
    status: MessageStatus = MessageStatus.NORMAL,
    error: str | None = None,
    run_id: str | None = None,
) -> str:
    message = Message(
        app_id=app_id,
        conversation_id=str(uuid4()),
        query="hello",
        message={"role": "user", "content": "hello"},
        answer="world",
        message_tokens=10,
        message_unit_price=Decimal(0),
        answer_tokens=20,
        answer_unit_price=Decimal(0),
        provider_response_latency=1.25,
        currency="USD",
        from_source=from_source,
        from_account_id=account_id,
        from_end_user_id=end_user_id,
        invoke_from=invoke_from,
        workflow_run_id=run_id,
        app_mode=AppMode.CHAT,
    )
    message._inputs = {}
    message.status = status
    message.error = error
    message.created_at = created_at
    _add(session, message)
    return message.id


def _run(
    session: Session,
    app_id: str,
    *,
    created_at: datetime,
    type: WorkflowType = WorkflowType.WORKFLOW,
    triggered_from: WorkflowRunTriggeredFrom = WorkflowRunTriggeredFrom.APP_RUN,
    status: WorkflowExecutionStatus = WorkflowExecutionStatus.SUCCEEDED,
    role: CreatorUserRole = CreatorUserRole.ACCOUNT,
    created_by: str = ME,
    elapsed: float = 2.5,
    tokens: int = 40,
    error: str | None = None,
    created_from: WorkflowAppLogCreatedFrom | None = None,
) -> str:
    run = WorkflowRun(
        id=str(uuid4()),
        tenant_id=TENANT,
        app_id=app_id,
        workflow_id=str(uuid4()),
        type=type,
        triggered_from=triggered_from,
        version="v1",
        graph="{}",
        inputs="{}",
        status=status,
        outputs="{}",
        error=error,
        elapsed_time=elapsed,
        total_tokens=tokens,
        total_steps=1,
        created_by_role=role,
        created_by=created_by,
        finished_at=created_at,
        exceptions_count=0,
    )
    # `created_at` is init=False on WorkflowRun (server default); set it after construction.
    run.created_at = created_at
    _add(session, run)
    if created_from is not None:
        log = WorkflowAppLog(
            tenant_id=TENANT,
            app_id=app_id,
            workflow_id=run.workflow_id,
            workflow_run_id=run.id,
            created_from=created_from,
            created_by_role=role,
            created_by=created_by,
        )
        _add(session, log)
    return run.id


def _managed_turn(session: Session, *, created_at: datetime, agent_app_id: str) -> str:
    agent = Agent(
        tenant_id=TENANT,
        name="运维助手",
        description="",
        role="",
        agent_kind=AgentKind.DIFY_AGENT,
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        app_id=agent_app_id,
        status=AgentStatus.ACTIVE,
        created_by=ME,
        updated_by=ME,
    )
    _add(session, agent)
    managed = ManagedSession(
        tenant_id=TENANT,
        agent_id=agent.id,
        agent_config_version_id=str(uuid4()),
        agent_config_version_kind="snapshot",
        title="排查告警",
        event_seq=0,
    )
    _add(session, managed)
    turn = ManagedSessionTurn(session_id=managed.id, tenant_id=TENANT, state=ManagedTurnState.DONE)
    turn.created_at = created_at
    turn.updated_at = created_at + timedelta(minutes=1)
    _add(session, turn)
    return turn.id


def _portal_name(session: Session, end_user_id: str, external_user_id: str, display_name: str) -> None:
    _add(
        session,
        EndUserIdentity(
            tenant_id=TENANT, end_user_id=end_user_id, external_user_id=external_user_id, display_name=display_name
        ),
    )


@pytest.fixture
def runs(sqlite_session: Session) -> SimpleNamespace:
    """One of each kind of run, an hour apart, newest first; and three that must stay out."""
    now = naive_utc_now()
    chat = _app(sqlite_session, "客服问答", AppMode.CHAT)
    flow = _app(sqlite_session, "报表生成", AppMode.WORKFLOW)
    advanced = _app(sqlite_session, "工单助手", AppMode.ADVANCED_CHAT)
    other = _app(sqlite_session, "别的空间的应用", AppMode.CHAT, tenant_id=OTHER_TENANT)
    lisi = _account(sqlite_session, "李四", "lisi@staffos.invalid")
    portal_visitor = _end_user(sqlite_session, chat, "s-1")
    _portal_name(sqlite_session, portal_visitor, "1001", "张三")
    anonymous = _end_user(sqlite_session, flow, "s-2")

    def at(hours: float) -> datetime:
        return now - timedelta(hours=hours)

    seen = SimpleNamespace(chat=chat, flow=flow, advanced=advanced, lisi=lisi, portal_visitor=portal_visitor)
    seen.managed = _managed_turn(sqlite_session, created_at=at(0.5), agent_app_id=str(uuid4()))
    seen.webapp = _message(sqlite_session, chat, created_at=at(1), end_user_id=portal_visitor)
    # An advanced-chat turn: the message is the row, its run lends status, duration and tokens.
    chat_run = _run(
        sqlite_session,
        advanced,
        created_at=at(2),
        type=WorkflowType.CHAT,
        triggered_from=WorkflowRunTriggeredFrom.DEBUGGING,
        status=WorkflowExecutionStatus.FAILED,
        elapsed=3.5,
        tokens=99,
        error="boom",
    )
    seen.debug = _message(
        sqlite_session,
        advanced,
        created_at=at(2),
        invoke_from=InvokeFrom.DEBUGGER,
        from_source=ConversationFromSource.CONSOLE,
        account_id=lisi,
        run_id=chat_run,
    )
    seen.legacy_console = _message(
        sqlite_session,
        chat,
        created_at=at(3),
        invoke_from=None,
        from_source=ConversationFromSource.CONSOLE,
        account_id=lisi,
    )
    seen.legacy_api = _message(
        sqlite_session,
        chat,
        created_at=at(4),
        invoke_from=None,
        status=MessageStatus.ERROR,
        error="x" * 500,
    )
    seen.web_run = _run(
        sqlite_session,
        flow,
        created_at=at(5),
        role=CreatorUserRole.END_USER,
        created_by=anonymous,
        created_from=WorkflowAppLogCreatedFrom.WEB_APP,
    )
    seen.scheduled = _run(
        sqlite_session,
        flow,
        created_at=at(6),
        triggered_from=WorkflowRunTriggeredFrom.SCHEDULE,
        status=WorkflowExecutionStatus.RUNNING,
    )
    seen.by_api = _run(
        sqlite_session,
        flow,
        created_at=at(7),
        status=WorkflowExecutionStatus.STOPPED,
        created_from=WorkflowAppLogCreatedFrom.SERVICE_API,
    )
    # Staying out: a pipeline run, an evaluation's run of the app under test, another workspace,
    # and one past the default window.
    _run(
        sqlite_session,
        flow,
        created_at=at(1),
        type=WorkflowType.RAG_PIPELINE,
        triggered_from=WorkflowRunTriggeredFrom.RAG_PIPELINE_RUN,
    )
    evaluated = _run(sqlite_session, flow, created_at=at(2))
    _add(
        sqlite_session,
        EvaluationRunItem(evaluation_run_id=str(uuid4()), workflow_run_id=evaluated, item_index=1),
    )
    _message(sqlite_session, other, created_at=at(1))
    seen.old = _message(sqlite_session, chat, created_at=now - timedelta(days=40), invoke_from=InvokeFrom.SERVICE_API)
    sqlite_session.commit()
    return seen


def _page(session: Session, filters: query.Filters | None = None, **paging: int) -> list[dict[str, object]]:
    rows, _ = query.page(
        session, TENANT, filters or query.Filters(), page=paging.get("page", 1), limit=paging.get("limit", 20)
    )
    return rows


def _ids(rows: list[dict[str, object]]) -> list[object]:
    return [row["id"] for row in rows]


class TestQuery:
    def test_every_run_once_newest_first(self, sqlite_session: Session, runs: SimpleNamespace):
        rows, total = query.page(sqlite_session, TENANT, query.Filters(), page=1, limit=20)
        assert total == 8
        assert _ids(rows) == [
            runs.managed,
            runs.webapp,
            runs.debug,
            runs.legacy_console,
            runs.legacy_api,
            runs.web_run,
            runs.scheduled,
            runs.by_api,
        ]
        assert [row["kind"] for row in rows] == ["managed_turn"] + ["message"] * 4 + ["workflow_run"] * 3

    def test_where_it_came_from_and_how_it_ended(self, sqlite_session: Session, runs: SimpleNamespace):
        seen = {row["id"]: (row["source"], row["status"]) for row in _page(sqlite_session)}
        assert seen == {
            runs.managed: ("managed", "succeeded"),
            runs.webapp: ("webapp", "succeeded"),
            runs.debug: ("debug", "failed"),
            runs.legacy_console: ("debug", "succeeded"),
            runs.legacy_api: ("api", "failed"),
            runs.web_run: ("webapp", "succeeded"),
            runs.scheduled: ("trigger", "running"),
            runs.by_api: ("api", "stopped"),
        }

    def test_duration_tokens_and_errors(self, sqlite_session: Session, runs: SimpleNamespace):
        rows = {row["id"]: row for row in _page(sqlite_session)}
        debug = rows[runs.debug]
        assert (debug["elapsed"], debug["tokens"], debug["error"]) == (3.5, 99, "boom")
        assert debug["app"] == {"id": runs.advanced, "name": "工单助手", "mode": "advanced-chat"}
        assert (rows[runs.webapp]["elapsed"], rows[runs.webapp]["tokens"]) == (1.25, 30)
        assert len(cast(str, rows[runs.legacy_api]["error"])) == query.ERROR_PREVIEW
        managed = rows[runs.managed]
        assert (managed["elapsed"], managed["tokens"]) == (60.0, None)
        assert cast(dict[str, object], managed["app"])["name"] == "运维助手"
        assert cast(str, managed["created_at"]).endswith("+00:00")

    def test_who_ran_it(self, sqlite_session: Session, runs: SimpleNamespace):
        operators = {row["id"]: row["operator"] for row in _page(sqlite_session)}
        assert operators[runs.webapp] == {"kind": "portal_user", "id": "1001", "name": "张三", "detail": "1001"}
        assert operators[runs.debug] == {
            "kind": "account",
            "id": runs.lisi,
            "name": "李四",
            "detail": "lisi@staffos.invalid",
        }
        anonymous = cast(dict[str, object], operators[runs.web_run])
        assert (anonymous["kind"], anonymous["name"], anonymous["detail"]) == ("end_user", "", "browser:s-2")
        managed = cast(dict[str, object], operators[runs.managed])
        assert (managed["kind"], managed["name"]) == ("managed_session", "排查告警")
        assert operators[runs.legacy_api] == {"kind": "end_user", "id": None, "name": "", "detail": ""}

    def test_the_last_thirty_days_unless_dates_say_otherwise(self, sqlite_session: Session, runs: SimpleNamespace):
        assert runs.old not in _ids(_page(sqlite_session))
        since = naive_utc_now() - timedelta(days=60)
        assert runs.old in _ids(_page(sqlite_session, query.Filters(since=since)))
        until = naive_utc_now() - timedelta(days=35)
        assert _ids(_page(sqlite_session, query.Filters(until=until))) == [runs.old]

    def test_filters(self, sqlite_session: Session, runs: SimpleNamespace):
        def ids(filters: query.Filters) -> list[object]:
            return _ids(_page(sqlite_session, filters))

        assert ids(query.Filters(source="webapp")) == [runs.webapp, runs.web_run]
        assert ids(query.Filters(status="failed")) == [runs.debug, runs.legacy_api]
        assert ids(query.Filters(app_id=runs.flow)) == [runs.web_run, runs.scheduled, runs.by_api]
        assert ids(query.Filters(keyword="工单")) == [runs.debug]
        assert ids(query.Filters(keyword="李四")) == [runs.debug, runs.legacy_console]
        assert ids(query.Filters(keyword="lisi@")) == [runs.debug, runs.legacy_console]
        assert ids(query.Filters(keyword="张三")) == [runs.webapp]
        assert ids(query.Filters(keyword="1001")) == [runs.webapp]
        assert ids(query.Filters(keyword="100")) == []

    def test_paging(self, sqlite_session: Session, runs: SimpleNamespace):
        rows, total = query.page(sqlite_session, TENANT, query.Filters(), page=3, limit=3)
        assert total == 8
        assert _ids(rows) == [runs.scheduled, runs.by_api]

    def test_parsing(self):
        parsed = query.parse_filters({"since": "2026-10-01T00:00:00+08:00", "source": "api", "keyword": " 张三 "})
        assert parsed.since == datetime(2026, 9, 30, 16, 0, 0)
        assert (parsed.source, parsed.keyword) == ("api", "张三")
        with pytest.raises(ValueError, match="source"):
            query.parse_filters({"source": "mail"})
        with pytest.raises(ValueError, match="status"):
            query.parse_filters({"status": "maybe"})
        with pytest.raises(ValueError, match="yesterday"):
            query.parse_filters({"until": "yesterday"})

    @pytest.mark.usefixtures("runs")
    def test_the_export_is_csv_excel_can_read(self):
        lines = "".join(query.export_csv(TENANT, query.Filters())).splitlines()
        assert lines[0] == "﻿" + ",".join(query.CSV_COLUMNS)
        assert len(lines) == 9
        assert "张三" in lines[2]
        assert "别的空间的应用" not in "".join(lines)


# -- portal users ----------------------------------------------------------------------------


class FakeRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()
        self.down = False

    def exists(self, key: str) -> int:
        if self.down:
            raise ConnectionError("redis is down")
        return int(key in self.keys)

    def set(self, key: str, _value: object, **_options: object) -> bool:
        if self.down:
            raise ConnectionError("redis is down")
        self.keys.add(key)
        return True


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(portal_users, "redis_client", fake)
    return fake


def _identities(session: Session) -> list[tuple[str, str, str]]:
    session.expire_all()
    return [
        (row.end_user_id, row.external_user_id, row.display_name)
        for row in session.scalars(sa.select(EndUserIdentity).order_by(EndUserIdentity.display_name))
    ]


class TestPortalUsers:
    @pytest.fixture
    def visitor(self, sqlite_session: Session) -> str:
        end_user = _end_user(sqlite_session, str(uuid4()), "s-1")
        sqlite_session.commit()
        return end_user

    def test_the_first_sighting_is_written_and_then_remembered(
        self, sqlite_session: Session, redis: FakeRedis, visitor: str
    ):
        portal_users.remember([visitor, visitor, str(uuid4())], external_user_id="1001", display_name="张三")
        assert _identities(sqlite_session) == [(visitor, "1001", "张三")]
        assert len(redis.keys) == 2

        sqlite_session.execute(sa.delete(EndUserIdentity))
        sqlite_session.commit()
        portal_users.remember([visitor], external_user_id="1001", display_name="张三")
        assert _identities(sqlite_session) == []

    @pytest.mark.usefixtures("redis")
    def test_somebody_else_behind_the_same_browser_replaces_the_name(self, sqlite_session: Session, visitor: str):
        portal_users.remember([visitor], external_user_id="1001", display_name="张三")
        portal_users.remember([visitor], external_user_id="2002", display_name="王五")
        assert _identities(sqlite_session) == [(visitor, "2002", "王五")]

    def test_without_redis_it_writes_every_time(self, sqlite_session: Session, redis: FakeRedis, visitor: str):
        redis.down = True
        portal_users.remember([visitor], external_user_id="1001", display_name="张三")
        portal_users.remember([visitor], external_user_id="1001", display_name="张三丰")
        assert _identities(sqlite_session) == [(visitor, "1001", "张三丰")]

    def test_a_failed_write_is_tried_again_and_never_raises(
        self, monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, redis: FakeRedis, visitor: str
    ):
        working = portal_users.get_session_maker

        def broken():
            raise RuntimeError("database is down")

        monkeypatch.setattr(portal_users, "get_session_maker", broken)
        portal_users.remember([visitor], external_user_id="1001", display_name="张三")
        assert redis.keys == set()
        monkeypatch.setattr(portal_users, "get_session_maker", working)
        portal_users.remember([visitor], external_user_id="1001", display_name="张三")
        assert _identities(sqlite_session) == [(visitor, "1001", "张三")]


# -- console --------------------------------------------------------------------------------


def _below(view: Callable[..., object], decorator: str) -> Callable[..., object]:
    func: object = view
    while func is not None:
        if func.__code__.co_qualname.startswith(decorator):  # type: ignore[attr-defined]
            return func  # type: ignore[return-value]
        func = getattr(func, "__wrapped__", None)
    raise AssertionError(f"{decorator} is no longer on the handler")


@pytest.fixture
def admin(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    def sign_in(is_admin: bool = True) -> None:
        account = SimpleNamespace(id=ME, is_admin_or_owner=is_admin)
        signed_in = AccountWithTenant(account=account, tenant_id=TENANT)  # type: ignore[arg-type]
        monkeypatch.setattr("controllers.console.wraps.current_account_with_tenant", lambda: signed_in)

    return sign_in


def _list(query_string: str = "") -> tuple[dict[str, object], int]:
    handler = _below(invocations_api.StaffOSInvocations.get, "with_session")
    with Flask(__name__).test_request_context(f"/?{query_string}"):
        return handler(invocations_api.StaffOSInvocations())  # type: ignore[return-value]


class TestConsole:
    def test_administrators_read_the_log(
        self, runs: SimpleNamespace, admin: Callable[[bool], None], config_overrides: Callable[..., None]
    ):
        config_overrides(STAFFOS_INVOCATION_LOG_ENABLED=True)
        admin(True)
        body, status = _list("limit=500&source=webapp")
        assert status == 200
        assert (body["total"], body["page"], body["limit"]) == (2, 1, query.MAX_PAGE_SIZE)
        assert body["default_days"] == query.DEFAULT_DAYS
        assert _ids(cast(list[dict[str, object]], body["data"])) == [runs.webapp, runs.web_run]

    def test_members_are_refused(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_INVOCATION_LOG_ENABLED=True)
        admin(False)
        with pytest.raises(Forbidden):
            _list()

    def test_switched_off_says_so(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_INVOCATION_LOG_ENABLED=False)
        admin(True)
        body, status = _list()
        assert status == 404
        assert body["code"] == "invocation_log_disabled"

    def test_a_malformed_filter_is_400(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_INVOCATION_LOG_ENABLED=True)
        admin(True)
        body, status = _list("status=maybe")
        assert status == 400
        assert body["code"] == "invalid_filters"

    @pytest.mark.usefixtures("runs")
    def test_the_export_downloads_as_csv(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_INVOCATION_LOG_ENABLED=True)
        admin(True)
        handler = _below(invocations_api.StaffOSInvocationExport.get, "with_current_tenant_id")
        with Flask(__name__).test_request_context("/?keyword=李四"):
            response = handler(invocations_api.StaffOSInvocationExport())
            assert isinstance(response, Response)
            assert response.mimetype == "text/csv"
            assert "invocations-" in response.headers["Content-Disposition"]
            lines = response.get_data(as_text=True).splitlines()
        assert len(lines) == 3
        assert all("李四" in line for line in lines[1:])


# -- switches and the telemetry export --------------------------------------------------------


class TestSwitch:
    class _Config(StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig):
        pass

    @pytest.mark.parametrize("name", ["STAFFOS_INVOCATION_LOG_ENABLED", "STAFFOS_TELEMETRY_EXPORT_ENABLED"])
    @pytest.mark.parametrize("mode", [True, False])
    def test_unset_follows_the_enterprise_mode(self, monkeypatch: pytest.MonkeyPatch, name: str, mode: bool):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", str(mode).lower())
        assert getattr(self._Config(), name) is mode

    def test_an_explicit_value_wins_over_the_mode(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", "true")
        monkeypatch.setenv("STAFFOS_TELEMETRY_EXPORT_ENABLED", "false")
        assert self._Config().STAFFOS_TELEMETRY_EXPORT_ENABLED is False


class FakeExporter:
    def __init__(self, config: object) -> None:
        self.config = config
        self.closed = False

    def shutdown(self) -> None:
        self.closed = True


@pytest.fixture
def telemetry(monkeypatch: pytest.MonkeyPatch, config_overrides: Callable[..., None]) -> SimpleNamespace:
    """Upstream's telemetry modules as they are, put back afterwards whatever ``enable`` did."""
    from enterprise.telemetry import exporter as exporter_module
    from extensions import ext_enterprise_telemetry
    from tasks.enterprise_telemetry_task import process_enterprise_telemetry

    for module, name in (
        (exporter_module, "is_enterprise_telemetry_enabled"),
        (ext_enterprise_telemetry, "is_enabled"),
        (ext_enterprise_telemetry, "_exporter"),
        (process_enterprise_telemetry, "queue"),
    ):
        monkeypatch.setattr(module, name, getattr(module, name))
    monkeypatch.setattr(ext_enterprise_telemetry, "_exporter", None)
    monkeypatch.setattr(exporter_module, "EnterpriseExporter", FakeExporter)
    shutdowns: list[Callable[[], None]] = []
    monkeypatch.setattr(atexit, "register", shutdowns.append)
    config_overrides(
        STAFFOS_TELEMETRY_EXPORT_ENABLED=True,
        ENTERPRISE_OTLP_ENDPOINT="http://collector:4318",
        DEPLOYMENT_EDITION=DeploymentEdition.COMMUNITY,
        ENTERPRISE_TELEMETRY_ENABLED=False,
    )
    celery = SimpleNamespace(conf=SimpleNamespace(imports=("tasks.ops_trace_task",)))
    return SimpleNamespace(
        app=SimpleNamespace(extensions={"celery": celery}),
        celery=celery,
        shutdowns=shutdowns,
        ext=ext_enterprise_telemetry,
        task=process_enterprise_telemetry,
    )


class TestTelemetryExport:
    def test_the_edition_gate_is_lifted_for_this_process(self, telemetry: SimpleNamespace):
        from core.telemetry import gateway

        assert gateway.is_enterprise_telemetry_enabled() is False
        assert telemetry_export.enable(telemetry.app) is True  # type: ignore[arg-type]
        assert gateway.is_enterprise_telemetry_enabled() is True
        assert telemetry.ext.is_enabled() is True

        exporter = telemetry.ext.get_enterprise_exporter()
        assert isinstance(exporter, FakeExporter)
        assert telemetry.shutdowns == [exporter.shutdown]
        assert telemetry.celery.conf.imports == ["tasks.ops_trace_task", telemetry_export.TASK_MODULE]
        assert telemetry.task.queue == telemetry_export.QUEUE

    def test_enabling_twice_changes_nothing_more(self, telemetry: SimpleNamespace):
        telemetry_export.enable(telemetry.app)  # type: ignore[arg-type]
        exporter = telemetry.ext.get_enterprise_exporter()
        telemetry_export.enable(telemetry.app)  # type: ignore[arg-type]
        assert telemetry.ext.get_enterprise_exporter() is exporter
        assert telemetry.celery.conf.imports.count(telemetry_export.TASK_MODULE) == 1

    @pytest.mark.parametrize(
        "settings",
        [
            {"ENTERPRISE_OTLP_ENDPOINT": "  "},
            {"STAFFOS_TELEMETRY_EXPORT_ENABLED": False},
            {"DEPLOYMENT_EDITION": DeploymentEdition.ENTERPRISE, "ENTERPRISE_TELEMETRY_ENABLED": True},
        ],
    )
    def test_left_alone_without_somewhere_to_send_or_when_upstream_does_it(
        self, telemetry: SimpleNamespace, config_overrides: Callable[..., None], settings: dict[str, object]
    ):
        config_overrides(**settings)
        assert telemetry_export.enable(telemetry.app) is False  # type: ignore[arg-type]
        assert telemetry.ext.get_enterprise_exporter() is None
        assert telemetry.celery.conf.imports == ("tasks.ops_trace_task",)

    def test_the_extension_only_tries_with_an_endpoint(
        self, telemetry: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, config_overrides: Callable[..., None]
    ):
        calls: list[object] = []

        def enable(app: object) -> bool:
            calls.append(app)
            return True

        monkeypatch.setattr(telemetry_export, "enable", enable)
        ext_staffos._register_telemetry_export(telemetry.app)  # type: ignore[arg-type]
        config_overrides(ENTERPRISE_OTLP_ENDPOINT="")
        ext_staffos._register_telemetry_export(telemetry.app)  # type: ignore[arg-type]
        assert calls == [telemetry.app]
