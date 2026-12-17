"""Mail newly started alerts to the workspace's administrators.

Email first, through upstream's mail extension (``MAIL_TYPE`` and friends), because every
deployment that sends invitations already has it configured; pushing to the portal-access message
centre waits for that interface (docs/staffos/ops-overview.md).

What gets mailed, and when:

* Only occurrences **opened** by the evaluation that just ran -- a condition that holds for a day
  is one email, not one every two minutes. Severity at least the workspace's minimum, and not
  silenced (a silence carried over from an earlier occurrence counts).
* **One email per recipient per evaluation**, listing everything new, so an incident that trips
  five rules at once is one message.
* Nothing when notifications are off, when the mail extension is not configured, or when nobody
  qualifies as a recipient. ``notified_at`` is stamped only on rows that were actually sent.

The email is plain enough to read in any client, in the recipient's console language, and links
back to the page rather than trying to be the page.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from configs import dify_config
from extensions.ext_mail import mail
from models.account import Account, AccountStatus, TenantAccountJoin, TenantAccountRole

from .alert_store import is_silenced
from .alerts import SEVERITY_RANK
from .models import OpsAlert
from .settings import Notification

logger = logging.getLogger(__name__)

_COMPONENTS = {
    "zh": {
        "api": "API",
        "database": "数据库",
        "redis": "Redis",
        "worker": "后台任务",
        "plugin_daemon": "插件服务",
        "code_sandbox": "代码沙箱",
        "agent_backend": "Agent 后端",
    },
    "en": {
        "api": "API",
        "database": "Database",
        "redis": "Redis",
        "worker": "Background jobs",
        "plugin_daemon": "Plugin daemon",
        "code_sandbox": "Code sandbox",
        "agent_backend": "Agent backend",
    },
}

_SEVERITY = {
    "zh": {"critical": "严重", "warning": "警告", "info": "提示"},
    "en": {"critical": "Critical", "warning": "Warning", "info": "Info"},
}

_TEXT = {
    "zh": {
        "subject": "[运行总览] {count} 条新告警：{first}",
        "intro": "工作空间「{workspace}」有 {count} 条新告警：",
        "open": "打开运行总览",
        "footer": "你收到这封邮件，是因为你是该工作空间的管理员，且运行总览的告警通知已开启。"
        "通知设置在运行总览页右上角。",
        "unknown": "某个应用",
    },
    "en": {
        "subject": "[Operations] {count} new alert(s): {first}",
        "intro": 'Workspace "{workspace}" has {count} new alert(s):',
        "open": "Open the operations overview",
        "footer": "You are receiving this because you administer this workspace and its operations alerts "
        "are mailed. Notification settings are at the top right of the operations overview.",
        "unknown": "An app",
    },
}


def _lang(account: Account) -> str:
    return "zh" if (account.interface_language or "").lower().startswith("zh") else "en"


def _duration(seconds: float, lang: str) -> str:
    minutes = max(int(seconds // 60), 0)
    if minutes < 60:
        return f"{minutes} 分钟" if lang == "zh" else f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} 小时 {rest} 分" if lang == "zh" else f"{hours}h {rest}m"
    days, hours = divmod(hours, 24)
    return f"{days} 天 {hours} 小时" if lang == "zh" else f"{days}d {hours}h"


def _seconds(value: Any) -> str:
    seconds = float(value or 0)
    if seconds < 60:
        return f"{seconds:.1f}s"
    if seconds < 3600:
        return f"{round(seconds / 60)}min"
    return f"{seconds / 3600:.1f}h"


def describe(kind: str, subject: Mapping[str, Any] | None, values: Mapping[str, Any], lang: str) -> str:
    """One alert as a sentence, the same sentence the page shows (web/staffos/ops/panels.tsx)."""
    name = (subject or {}).get("name") or _TEXT[lang]["unknown"]
    component = _COMPONENTS[lang].get(str(values.get("component")), str(values.get("component")))
    zh = lang == "zh"
    match kind:
        case "failure_spike":
            runs = int(values.get("runs") or 0)
            failed = int(values.get("failed") or 0)
            rate = f"{failed / runs:.0%}" if runs else "—"
            return (
                f"「{name}」近两小时失败率 {rate}（{failed} / {runs}）"
                if zh
                else f'"{name}" failed {rate} of runs in the last two hours ({failed} / {runs})'
            )
        case "latency_regression":
            p95, baseline = _seconds(values.get("p95")), _seconds(values.get("baseline"))
            return (
                f"「{name}」近两小时 P95 耗时 {p95}，近 7 天为 {baseline}"
                if zh
                else f'"{name}" P95 latency is {p95} in the last two hours, against {baseline} over 7 days'
            )
        case "stuck_run":
            duration = _duration(int(values.get("minutes") or 0) * 60, lang)
            return (
                f"「{name}」有一次运行已持续 {duration} 未结束"
                if zh
                else f'A run of "{name}" has been going for {duration}'
            )
        case "human_input_backlog":
            count, duration = values.get("count"), _duration(values.get("waited_s") or 0, lang)
            return (
                f"「{name}」有 {count} 张人工确认表单，最久已等 {duration}"
                if zh
                else f'"{name}" has {count} forms waiting on people, the oldest for {duration}'
            )
        case "queue_backlog":
            queue, length = values.get("queue"), values.get("length")
            return f"队列 {queue} 积压 {length} 个任务" if zh else f"Queue {queue} has {length} tasks waiting"
        case "turn_backlog":
            count, duration = values.get("count"), _duration(values.get("waited_s") or 0, lang)
            return (
                f"{count} 个托管轮次在排队，最久已等 {duration}"
                if zh
                else f"{count} managed turns are queued, the oldest for {duration}"
            )
        case "budget_stopped":
            title = values.get("title") or ""
            return f"托管会话「{title}」因预算用尽停止" if zh else f'Managed session "{title}" stopped at its budget'
        case "component_down":
            return f"{component}无响应" if zh else f"{component} is not responding"
        case "component_slow":
            return f"{component}响应变慢" if zh else f"{component} is responding slowly"
        case _:
            return kind


def recipients(session: Session, tenant_id: str, notification: Notification) -> list[Account]:
    """Owners and admins of the workspace -- all of them, or the ones the settings name. Someone
    named who has since lost the role is not mailed: the alert links to a page they cannot open."""
    stmt = (
        sa.select(Account)
        .join(TenantAccountJoin, TenantAccountJoin.account_id == Account.id)
        .where(
            TenantAccountJoin.tenant_id == tenant_id,
            TenantAccountJoin.role.in_([TenantAccountRole.OWNER, TenantAccountRole.ADMIN]),
            Account.status == AccountStatus.ACTIVE,
        )
    )
    accounts = list(session.scalars(stmt).all())
    if notification.recipients is not None:
        chosen = set(notification.recipients)
        accounts = [account for account in accounts if account.id in chosen]
    return [account for account in accounts if account.email]


def due(rows: Sequence[OpsAlert], notification: Notification, now: datetime) -> list[OpsAlert]:
    if not notification.enabled:
        return []
    floor = SEVERITY_RANK.get(notification.min_severity, 0)
    return [
        row
        for row in rows
        if SEVERITY_RANK.get(row.severity, 9) <= floor and not is_silenced(row, now) and row.notified_at is None
    ]


def render(workspace: str, rows: Sequence[OpsAlert], lang: str) -> tuple[str, str]:
    text = _TEXT[lang]
    ordered = sorted(rows, key=lambda row: SEVERITY_RANK.get(row.severity, 9))
    lines = []
    for row in ordered:
        detail = row.detail or {}
        lines.append((row.severity, describe(row.kind, detail.get("subject"), detail.get("values") or {}, lang)))
    subject = text["subject"].format(count=len(lines), first=lines[0][1])
    link = f"{dify_config.CONSOLE_WEB_URL.rstrip('/')}/ops"
    items = "".join(
        f'<li style="margin:4px 0"><strong>[{html.escape(_SEVERITY[lang].get(severity, severity))}]</strong> '
        f"{html.escape(line)}</li>"
        for severity, line in lines
    )
    body = (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;font-size:14px;color:#101828">'
        f"<p>{html.escape(text['intro'].format(workspace=workspace, count=len(lines)))}</p>"
        f'<ul style="padding-left:20px">{items}</ul>'
        f'<p><a href="{html.escape(link)}">{html.escape(text["open"])}</a></p>'
        f'<p style="color:#667085;font-size:12px">{html.escape(text["footer"])}</p>'
        "</div>"
    )
    return subject, body


def send(
    session: Session,
    *,
    tenant_id: str,
    workspace: str,
    rows: Sequence[OpsAlert],
    notification: Notification,
    now: datetime,
) -> int:
    """Mail what is due. Returns how many recipients were mailed."""
    pending = due(rows, notification, now)
    if not pending:
        return 0
    if not mail.is_inited():
        logger.info("staffos ops: %s new alert(s) for %s, but mail is not configured", len(pending), tenant_id)
        return 0
    sent = 0
    for account in recipients(session, tenant_id, notification):
        subject, body = render(workspace, pending, _lang(account))
        try:
            mail.send(to=account.email, subject=subject, html=body)
            sent += 1
        except Exception:
            logger.exception("staffos ops: could not mail alerts to %s", account.id)
    if sent:
        for row in pending:
            row.notified_at = now
    return sent
