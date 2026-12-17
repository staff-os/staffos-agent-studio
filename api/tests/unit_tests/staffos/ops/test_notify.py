from datetime import datetime

import pytest
from sqlalchemy.orm import Session

from staffos.ops import alert_store, alerts, notify
from staffos.ops.settings import Notification

from . import factories as f

NOW = datetime(2026, 10, 30, 9, 40, 0)
APP = {"type": "app", "id": "w1", "name": "比价", "mode": "workflow"}


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    return sqlite_session


class FakeMail:
    def __init__(self, ready: bool = True):
        self.ready = ready
        self.sent: list[tuple[str, str, str]] = []

    def is_inited(self) -> bool:
        return self.ready

    def send(self, *, to: str, subject: str, html: str) -> None:
        self.sent.append((to, subject, html))


@pytest.fixture
def mail(monkeypatch: pytest.MonkeyPatch) -> FakeMail:
    fake = FakeMail()
    monkeypatch.setattr(notify, "mail", fake)
    return fake


def opened(session: Session):
    return alert_store.sync(
        session,
        f.TENANT,
        [
            alerts._alert("failure_spike", alerts.CRITICAL, subject=APP, failed=12, runs=40),
            alerts._alert("queue_backlog", alerts.WARNING, queue="workflow", length=150),
        ],
        NOW,
    )


def test_nothing_is_mailed_while_notifications_are_off(session: Session, mail: FakeMail):
    f.account(session, "所有者", role="owner", at=NOW)
    rows = opened(session)
    assert (
        notify.send(session, tenant_id=f.TENANT, workspace="演示", rows=rows, notification=Notification(), now=NOW) == 0
    )
    assert mail.sent == []


def test_one_email_per_admin_with_what_is_severe_enough(session: Session, mail: FakeMail):
    owner = f.account(session, "所有者", role="owner", at=NOW)
    f.account(session, "管理员", role="admin", language="en-US", at=NOW)
    f.account(session, "编辑", role="editor", at=NOW)
    f.account(session, "离职", role="admin", status="banned", at=NOW)
    rows = opened(session)

    sent = notify.send(
        session,
        tenant_id=f.TENANT,
        workspace="演示",
        rows=rows,
        notification=Notification(enabled=True, min_severity="critical"),
        now=NOW,
    )

    assert sent == 2
    subjects = sorted(subject for _, subject, _ in mail.sent)
    assert subjects == [
        '[Operations] 1 new alert(s): "比价" failed 30% of runs in the last two hours (12 / 40)',
        "[运行总览] 1 条新告警：「比价」近两小时失败率 30%（12 / 40）",
    ]
    assert all("/ops" in body for _, _, body in mail.sent)
    spike = next(row for row in rows if row.kind == "failure_spike")
    backlog = next(row for row in rows if row.kind == "queue_backlog")
    assert spike.notified_at == NOW
    assert backlog.notified_at is None
    assert owner in {account.id for account in notify.recipients(session, f.TENANT, Notification(enabled=True))}


def test_named_recipients_and_silences_are_respected(session: Session, mail: FakeMail):
    owner = f.account(session, "所有者", role="owner", at=NOW)
    f.account(session, "管理员", role="admin", at=NOW)
    rows = opened(session)
    alert_store.silence(next(row for row in rows if row.kind == "queue_backlog"), owner, 60, NOW)

    notify.send(
        session,
        tenant_id=f.TENANT,
        workspace="演示",
        rows=rows,
        notification=Notification(enabled=True, min_severity="warning", recipients=[owner]),
        now=NOW,
    )

    assert len(mail.sent) == 1
    assert "1 条新告警" in mail.sent[0][1]


def test_unconfigured_mail_sends_nothing_and_stamps_nothing(session: Session, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(notify, "mail", FakeMail(ready=False))
    f.account(session, "所有者", role="owner", at=NOW)
    rows = opened(session)
    notification = Notification(enabled=True, min_severity="info")
    assert (
        notify.send(session, tenant_id=f.TENANT, workspace="演示", rows=rows, notification=notification, now=NOW) == 0
    )
    assert all(row.notified_at is None for row in rows)


def test_every_kind_reads_as_a_sentence():
    values = {
        "runs": 10,
        "failed": 5,
        "p95": 4000,
        "baseline": 90,
        "minutes": 95,
        "count": 3,
        "waited_s": 7200,
        "queue": "workflow",
        "length": 120,
        "title": "夜班",
        "component": "redis",
    }
    for kind in (
        "failure_spike",
        "latency_regression",
        "stuck_run",
        "human_input_backlog",
        "queue_backlog",
        "turn_backlog",
        "budget_stopped",
        "component_down",
        "component_slow",
    ):
        for lang in ("zh", "en"):
            text = notify.describe(kind, APP, values, lang)
            assert text
            assert text != kind
    assert notify.describe("latency_regression", APP, values, "zh") == "「比价」近两小时 P95 耗时 1.1h，近 7 天为 2min"
    assert notify.describe("stuck_run", APP, values, "en") == 'A run of "比价" has been going for 1h 35m'
    assert notify.describe("component_down", None, values, "zh") == "Redis无响应"
