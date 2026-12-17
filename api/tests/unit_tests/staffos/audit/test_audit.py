"""The audit log: what is written and what is left out, reading it back, the export, the purge,
the console endpoints and the switches."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
import sqlalchemy as sa
from flask import Blueprint, Flask, Response
from sqlalchemy.orm import Session, sessionmaker
from werkzeug.exceptions import Forbidden

from configs.staffos import StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig
from controllers.staffos import audit_api
from extensions import ext_staffos
from libs.datetime_utils import naive_utc_now
from libs.login import AccountWithTenant
from models.account import Account
from staffos.audit import query, recorder, tasks
from staffos.audit.models import AuditEvent, AuditLog

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())
ME = str(uuid4())


class FakeRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()
        self.down = False

    def set(self, key: str, _value: object, *, nx: bool = False, **_options: object) -> bool:
        if self.down:
            raise ConnectionError("redis is down")
        if nx and key in self.keys:
            return False
        self.keys.add(key)
        return True


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(recorder, "redis_client", fake)
    return fake


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    def sign_in(present: bool = True) -> None:
        account = SimpleNamespace(id=ME, name="张三", email="zhangsan@staffos.invalid") if present else None
        monkeypatch.setattr(
            recorder, "current_account_with_tenant_optional", lambda: (account, TENANT if present else None)
        )

    sign_in()
    return sign_in


@pytest.fixture
def app() -> Flask:
    app = Flask(__name__)
    console = Blueprint("console", __name__, url_prefix="/console/api")

    def ok(**_path_args: object) -> str:
        return "ok"

    def refused(**_path_args: object) -> Response:
        return Response("no", status=403)

    console.add_url_rule("/apps", "apps", ok, methods=["GET"])
    console.add_url_rule("/apps/<uuid:app_id>/workflows/draft", "draft", ok, methods=["POST"])
    console.add_url_rule("/apps/<uuid:app_id>", "app", ok, methods=["DELETE"])
    console.add_url_rule("/apps/<uuid:app_id>/export", "export", ok, methods=["GET"])
    console.add_url_rule("/apps/<uuid:app_id>/refused", "refused", refused, methods=["POST"])
    console.add_url_rule("/refresh-token", "refresh", ok, methods=["POST"])
    console.add_url_rule("/login", "login", ok, methods=["POST"])
    console.add_url_rule("/logout", "logout", ok, methods=["POST"])
    app.register_blueprint(console)

    web = Blueprint("web", __name__, url_prefix="/api")

    def denied() -> Response:
        recorder.note(
            AuditEvent.WEBAPP_DENIED,
            tenant_id=TENANT,
            external_id="1001",
            external_name="张三",
            resource_type="app",
            resource_id="a1",
        )
        return Response("no", status=401)

    web.add_url_rule("/site", "site", denied, methods=["GET"])
    web.add_url_rule("/meta", "meta", ok, methods=["GET"])
    app.register_blueprint(web)
    app.before_request(recorder.before_request)
    app.after_request(recorder.after_request)
    return app


def _account(session: Session) -> None:
    account = Account(name="张三", email="zhangsan@staffos.invalid")
    account.id = ME
    session.add(account)
    session.commit()


def _rows(session: Session) -> list[AuditLog]:
    session.expire_all()
    return list(session.scalars(sa.select(AuditLog).order_by(AuditLog.created_at, AuditLog.id)))


APP_ID = str(uuid4())


@pytest.mark.usefixtures("redis", "signed_in")
class TestRecorder:
    def test_a_change_is_recorded_with_who_what_and_where_but_not_the_body(self, app: Flask, sqlite_session: Session):
        app.test_client().post(
            f"/console/api/apps/{APP_ID}/workflows/draft",
            json={"graph": "secret prompt"},
            headers={"User-Agent": "UA/1", "X-Forwarded-For": "10.1.2.3"},
        )
        (row,) = _rows(sqlite_session)
        assert row.event == AuditEvent.REQUEST
        assert (row.actor_account_id, row.actor_name, row.actor_email) == (ME, "张三", "zhangsan@staffos.invalid")
        assert row.tenant_id == TENANT
        assert row.method == "POST"
        assert row.route == "/console/api/apps/<uuid:app_id>/workflows/draft"
        assert row.path == f"/console/api/apps/{APP_ID}/workflows/draft"
        assert (row.resource_type, row.resource_id) == ("app", APP_ID)
        assert row.status_code == 200
        assert row.user_agent == "UA/1"
        assert "secret prompt" not in row.detail
        assert json.loads(row.detail) == {"path_args": {"app_id": APP_ID}}

    def test_reads_are_left_out_but_exports_are_not(self, app: Flask, sqlite_session: Session):
        client = app.test_client()
        client.get("/console/api/apps")
        client.get(f"/console/api/apps/{APP_ID}/export")
        assert [row.route for row in _rows(sqlite_session)] == ["/console/api/apps/<uuid:app_id>/export"]

    def test_token_refreshes_are_left_out(self, app: Flask, sqlite_session: Session):
        app.test_client().post("/console/api/refresh-token")
        assert _rows(sqlite_session) == []

    def test_repeats_collapse_but_deletions_and_failures_do_not(self, app: Flask, sqlite_session: Session):
        client = app.test_client()
        for _ in range(3):
            client.post(f"/console/api/apps/{APP_ID}/workflows/draft")
            client.post(f"/console/api/apps/{APP_ID}/refused")
        client.delete(f"/console/api/apps/{APP_ID}")
        client.delete(f"/console/api/apps/{APP_ID}")
        routes = [row.route for row in _rows(sqlite_session)]
        assert routes.count("/console/api/apps/<uuid:app_id>/workflows/draft") == 1
        assert routes.count("/console/api/apps/<uuid:app_id>/refused") == 3
        assert routes.count("/console/api/apps/<uuid:app_id>") == 2

    def test_without_redis_everything_is_recorded(self, app: Flask, redis: FakeRedis, sqlite_session: Session):
        redis.down = True
        client = app.test_client()
        client.post(f"/console/api/apps/{APP_ID}/workflows/draft")
        client.post(f"/console/api/apps/{APP_ID}/workflows/draft")
        assert len(_rows(sqlite_session)) == 2

    @pytest.mark.parametrize(("status", "event"), [(200, AuditEvent.SIGNIN), (401, AuditEvent.SIGNIN_FAILED)])
    def test_a_password_sign_in_keeps_the_email_and_never_the_password(
        self,
        app: Flask,
        sqlite_session: Session,
        signed_in: Callable[[bool], None],
        monkeypatch: pytest.MonkeyPatch,
        status: int,
        event: str,
    ):
        signed_in(False)
        monkeypatch.setattr(recorder, "_view_class_name", lambda: recorder._LOGIN_VIEW)
        app.view_functions["console.login"] = lambda: Response("", status=status)
        app.test_client().post("/console/api/login", json={"email": "admin@staffos.invalid", "password": "hunter2"})
        (row,) = _rows(sqlite_session)
        assert row.event == event
        assert row.actor_account_id is None
        assert json.loads(row.detail) == {"email": "admin@staffos.invalid"}
        assert "hunter2" not in row.detail

    def test_a_sign_in_without_a_workspace_is_a_failure(
        self, app: Flask, sqlite_session: Session, signed_in: Callable[[bool], None], monkeypatch: pytest.MonkeyPatch
    ):
        signed_in(False)
        monkeypatch.setattr(recorder, "_view_class_name", lambda: recorder._LOGIN_VIEW)
        app.view_functions["console.login"] = lambda: {"result": "fail", "data": "workspace not found"}
        app.test_client().post("/console/api/login", json={"email": "admin@staffos.invalid", "password": "x"})
        (row,) = _rows(sqlite_session)
        assert (row.event, row.status_code) == (AuditEvent.SIGNIN_FAILED, 200)
        assert json.loads(row.detail) == {"email": "admin@staffos.invalid", "reason": "no_workspace"}

    def test_a_sign_in_is_put_down_to_the_account_it_opened(
        self, app: Flask, sqlite_session: Session, signed_in: Callable[[bool], None], monkeypatch: pytest.MonkeyPatch
    ):
        _account(sqlite_session)
        signed_in(False)
        monkeypatch.setattr(recorder, "_view_class_name", lambda: recorder._LOGIN_VIEW)
        app.test_client().post("/console/api/login", json={"email": "ZhangSan@staffos.invalid", "password": "x"})
        (row,) = _rows(sqlite_session)
        assert row.event == AuditEvent.SIGNIN
        assert (row.actor_account_id, row.actor_name) == (ME, "张三")

    def test_a_sign_out_is_put_down_to_whoever_signed_out(
        self, app: Flask, sqlite_session: Session, signed_in: Callable[[bool], None], monkeypatch: pytest.MonkeyPatch
    ):
        _account(sqlite_session)
        monkeypatch.setattr(recorder, "_view_class_name", lambda: recorder._LOGOUT_VIEW)

        def sign_out() -> str:
            signed_in(False)
            return "ok"

        app.view_functions["console.logout"] = sign_out
        app.test_client().post("/console/api/logout")
        (row,) = _rows(sqlite_session)
        assert row.event == AuditEvent.SIGNOUT
        assert (row.actor_account_id, row.actor_name, row.tenant_id) == (ME, "张三", TENANT)

    def test_a_noted_event_is_recorded_off_the_console(self, app: Flask, sqlite_session: Session):
        client = app.test_client()
        client.get("/api/meta")
        client.get("/api/site")
        (row,) = _rows(sqlite_session)
        assert row.event == AuditEvent.WEBAPP_DENIED
        assert (row.actor_external_id, row.actor_external_name) == ("1001", "张三")
        assert (row.resource_type, row.resource_id) == ("app", "a1")
        assert row.status_code == 401

    def test_a_failed_write_never_costs_the_request_its_answer(self, app: Flask, monkeypatch: pytest.MonkeyPatch):
        def broken() -> Callable[[], Session]:
            raise RuntimeError("database is down")

        monkeypatch.setattr(recorder, "get_session_maker", broken)
        response = app.test_client().post(f"/console/api/apps/{APP_ID}/workflows/draft")
        assert response.status_code == 200
        assert response.get_data(as_text=True) == "ok"


# -- reading back ---------------------------------------------------------------------------


def _log(session: Session, **values: object) -> None:
    row = AuditLog(
        tenant_id=values.pop("tenant_id", TENANT),
        event=values.pop("event", AuditEvent.REQUEST),
        actor_name=values.pop("actor_name", "张三"),
        actor_email=values.pop("actor_email", "zhangsan@staffos.invalid"),
        method="POST",
        route="/console/api/apps",
        path=values.pop("path", "/console/api/apps"),
        status_code=values.pop("status_code", 200),
        created_at=values.pop("created_at", naive_utc_now()),
        **values,
    )
    session.add(row)
    session.commit()


class TestQuery:
    @pytest.fixture(autouse=True)
    def logs(self, sqlite_session: Session) -> None:
        now = naive_utc_now()
        _log(sqlite_session, actor_name="张三", created_at=now - timedelta(days=2))
        _log(sqlite_session, actor_name="李四", status_code=403, created_at=now - timedelta(hours=1))
        _log(sqlite_session, tenant_id=None, event=AuditEvent.SIGNIN_FAILED, actor_name="", status_code=401)
        _log(sqlite_session, tenant_id=OTHER_TENANT, actor_name="别的空间")

    def _names(self, session: Session, filters: query.Filters) -> list[str]:
        rows, _ = query.page(session, TENANT, filters, page=1, limit=20)
        return [row.actor_name for row in rows]

    def test_the_workspace_and_the_unattributed_newest_first(self, sqlite_session: Session):
        rows, total = query.page(sqlite_session, TENANT, query.Filters(), page=1, limit=20)
        assert total == 3
        assert [row.actor_name for row in rows] == ["", "李四", "张三"]

    def test_filters(self, sqlite_session: Session):
        assert self._names(sqlite_session, query.Filters(keyword="李")) == ["李四"]
        assert self._names(sqlite_session, query.Filters(outcome="failure")) == ["", "李四"]
        assert self._names(sqlite_session, query.Filters(event=AuditEvent.SIGNIN_FAILED)) == [""]
        since = naive_utc_now() - timedelta(days=1)
        assert self._names(sqlite_session, query.Filters(since=since)) == ["", "李四"]
        assert self._names(sqlite_session, query.Filters(until=since)) == ["张三"]

    def test_paging(self, sqlite_session: Session):
        rows, total = query.page(sqlite_session, TENANT, query.Filters(), page=2, limit=2)
        assert total == 3
        assert [row.actor_name for row in rows] == ["张三"]

    def test_parsing(self):
        parsed = query.parse_filters({"since": "2026-10-01T00:00:00+08:00", "outcome": "success"})
        assert parsed.since == datetime(2026, 9, 30, 16, 0, 0)
        with pytest.raises(ValueError, match="outcome"):
            query.parse_filters({"outcome": "maybe"})
        with pytest.raises(ValueError):
            query.parse_filters({"since": "yesterday"})

    def test_the_export_is_csv_excel_can_read(self):
        lines = "".join(query.export_csv(TENANT, query.Filters())).splitlines()
        assert lines[0].startswith("\ufefftime_utc,event,actor_name")
        assert len(lines) == 4
        assert "别的空间" not in "".join(lines)


class TestPurge:
    def test_rows_past_retention_go_in_batches(
        self, sqlite_session: Session, sqlite_session_factory: sessionmaker[Session]
    ):
        now = naive_utc_now()
        for days in (400, 300, 200, 10):
            _log(sqlite_session, actor_name=f"{days}", created_at=now - timedelta(days=days))
        removed = tasks.purge(sqlite_session_factory, before=now - timedelta(days=180), batch_size=2)
        assert removed == 3
        assert [row.actor_name for row in _rows(sqlite_session)] == ["10"]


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
    handler = _below(audit_api.StaffOSAuditLogs.get, "with_session")
    with Flask(__name__).test_request_context(f"/?{query_string}"):
        return handler(audit_api.StaffOSAuditLogs())  # type: ignore[return-value]


class TestConsole:
    def test_administrators_read_the_log(
        self, sqlite_session: Session, admin: Callable[[bool], None], config_overrides: Callable[..., None]
    ):
        config_overrides(STAFFOS_AUDIT_LOG_ENABLED=True)
        admin(True)
        _log(sqlite_session, actor_name="张三")
        body, status = _list("limit=500")
        assert status == 200
        assert body["limit"] == query.MAX_PAGE_SIZE
        assert body["retention_days"] == 180
        entries = cast(list[dict[str, dict[str, str]]], body["data"])
        assert [entry["actor"]["name"] for entry in entries] == ["张三"]

    def test_members_are_refused(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_AUDIT_LOG_ENABLED=True)
        admin(False)
        with pytest.raises(Forbidden):
            _list()

    def test_switched_off_says_so(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_AUDIT_LOG_ENABLED=False)
        admin(True)
        body, status = _list()
        assert status == 404
        assert body["code"] == "audit_log_disabled"

    def test_a_malformed_filter_is_400(self, admin: Callable[[bool], None], config_overrides: Callable[..., None]):
        config_overrides(STAFFOS_AUDIT_LOG_ENABLED=True)
        admin(True)
        body, status = _list("outcome=maybe")
        assert status == 400
        assert body["code"] == "invalid_filters"

    def test_the_export_downloads_as_csv(
        self, sqlite_session: Session, admin: Callable[[bool], None], config_overrides: Callable[..., None]
    ):
        config_overrides(STAFFOS_AUDIT_LOG_ENABLED=True)
        admin(True)
        _log(sqlite_session, actor_name="张三")
        handler = _below(audit_api.StaffOSAuditLogExport.get, "with_current_tenant_id")
        with Flask(__name__).test_request_context("/"):
            response = handler(audit_api.StaffOSAuditLogExport())
            assert isinstance(response, Response)
            assert response.mimetype == "text/csv"
            assert "attachment" in response.headers["Content-Disposition"]
            assert "张三" in response.get_data(as_text=True)


# -- switches and wiring --------------------------------------------------------------------


class TestSwitch:
    class _Config(StaffOSEnterpriseModeConfig, StaffOSGovernanceConfig):
        pass

    @pytest.mark.parametrize(("mode", "expected"), [(True, True), (False, False)])
    def test_unset_follows_the_enterprise_mode(self, monkeypatch: pytest.MonkeyPatch, mode: bool, expected: bool):
        monkeypatch.delenv("STAFFOS_AUDIT_LOG_ENABLED", raising=False)
        monkeypatch.setenv("STAFFOS_ENTERPRISE_MODE", str(mode).lower())
        assert self._Config().STAFFOS_AUDIT_LOG_ENABLED is expected

    @pytest.mark.parametrize(("days", "accepted"), [(0, True), (180, True), (365, True), (179, False), (30, False)])
    def test_retention_is_forever_or_at_least_six_months(
        self, monkeypatch: pytest.MonkeyPatch, days: int, accepted: bool
    ):
        monkeypatch.setenv("STAFFOS_AUDIT_LOG_RETENTION_DAYS", str(days))
        if accepted:
            assert days == self._Config().STAFFOS_AUDIT_LOG_RETENTION_DAYS
        else:
            with pytest.raises(ValueError, match="at least 180"):
                self._Config()


@pytest.fixture
def fake_app() -> SimpleNamespace:
    hooks: list[object] = []
    celery = SimpleNamespace(conf=SimpleNamespace(beat_schedule={}))
    return SimpleNamespace(
        before_request=hooks.append,
        after_request=hooks.append,
        hooks=hooks,
        extensions={"celery": celery},
        celery=celery,
    )


def test_the_hook_and_the_purge_are_wired_with_the_switch(
    fake_app: SimpleNamespace, config_overrides: Callable[..., None]
):
    config_overrides(STAFFOS_AUDIT_LOG_ENABLED=True, STAFFOS_AUDIT_LOG_RETENTION_DAYS=180)
    ext_staffos._register_audit_log(fake_app)  # type: ignore[arg-type]
    assert fake_app.hooks == [recorder.before_request, recorder.after_request]
    entry = fake_app.celery.conf.beat_schedule["staffos_audit_log_purge"]
    assert entry["task"] == tasks.purge_audit_logs_task.name


@pytest.mark.parametrize(("switch", "days"), [(False, 180), (True, 0)])
def test_nothing_is_scheduled_without_the_switch_or_a_retention(
    fake_app: SimpleNamespace, config_overrides: Callable[..., None], switch: bool, days: int
):
    config_overrides(STAFFOS_AUDIT_LOG_ENABLED=switch, STAFFOS_AUDIT_LOG_RETENTION_DAYS=days)
    ext_staffos._register_audit_log(fake_app)  # type: ignore[arg-type]
    assert "staffos_audit_log_purge" not in fake_app.celery.conf.beat_schedule
    assert fake_app.hooks == ([recorder.before_request, recorder.after_request] if switch else [])
